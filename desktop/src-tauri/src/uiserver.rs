//! Local UI server on 127.0.0.1:47611: serves the bundled web IDE and proxies `/api` (HTTP and
//! WebSocket) and `/openapi.json` to the service, exactly as the Vite dev server does.
//!
//! Serving the IDE from the origin the service already allows keeps the service's security
//! model (Host allow-list, Origin checks, token) unchanged (docs/design/desktop-updater.md §2).
//! Requests are forwarded with their `Host`, `Origin`, `Authorization` and
//! `Sec-WebSocket-Protocol` headers untouched, so the service makes every security decision.
//! This server itself only refuses unexpected `Host` values (DNS rebinding) and path traversal.

use std::convert::Infallible;
use std::net::{Ipv4Addr, SocketAddr};
use std::path::{Component, Path, PathBuf};
use std::sync::Arc;

use bytes::Bytes;
use http_body_util::{BodyExt as _, Full, combinators::BoxBody};
use hyper::body::Incoming;
use hyper::header::{self, HeaderValue};
use hyper::service::service_fn;
use hyper::{Request, Response, StatusCode};
use hyper_util::rt::TokioIo;
use tokio::net::TcpListener;

type Body = BoxBody<Bytes, Box<dyn std::error::Error + Send + Sync>>;

/// The IDE's production Content-Security-Policy (docs/modules/web.md, "Security"), sent as a
/// header so `frame-ancestors` applies.
pub const CSP: &str = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; \
font-src 'self'; connect-src 'self' ws://127.0.0.1:47611; manifest-src 'self'; object-src 'none'; \
base-uri 'none'; form-action 'none'; frame-ancestors 'none'";

#[derive(Debug, Clone)]
pub struct Config {
    pub web_root: PathBuf,
    pub upstream_port: u16,
    pub port: u16,
}

fn full(status: StatusCode, text: &str) -> Response<Body> {
    let mut r = Response::new(
        Full::new(Bytes::from(text.to_string()))
            .map_err(|never| match never {})
            .boxed(),
    );
    *r.status_mut() = status;
    r.headers_mut().insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("text/plain; charset=utf-8"),
    );
    r
}

fn mime(path: &Path) -> &'static str {
    match path.extension().and_then(|e| e.to_str()).unwrap_or("") {
        "html" => "text/html; charset=utf-8",
        "js" | "mjs" => "text/javascript; charset=utf-8",
        "css" => "text/css; charset=utf-8",
        "json" | "map" => "application/json",
        "svg" => "image/svg+xml",
        "png" => "image/png",
        "ico" => "image/x-icon",
        "woff2" => "font/woff2",
        "woff" => "font/woff",
        "txt" | "md" => "text/plain; charset=utf-8",
        "webmanifest" => "application/manifest+json",
        "wasm" => "application/wasm",
        _ => "application/octet-stream",
    }
}

/// Map a request path to a file under `root`; `None` for anything that could escape it.
pub fn resolve(root: &Path, uri_path: &str) -> Option<PathBuf> {
    let decoded = percent_decode(uri_path)?;
    let rel = decoded.trim_start_matches('/');
    let mut out = root.to_path_buf();
    for c in Path::new(rel).components() {
        match c {
            Component::Normal(p) => out.push(p),
            Component::CurDir => {}
            _ => return None,
        }
    }
    if rel.contains('\\') || rel.contains('\0') {
        return None;
    }
    Some(out)
}

fn percent_decode(s: &str) -> Option<String> {
    let b = s.as_bytes();
    let mut out = Vec::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%' {
            let hex = std::str::from_utf8(b.get(i + 1..i + 3)?).ok()?;
            out.push(u8::from_str_radix(hex, 16).ok()?);
            i += 3;
        } else {
            out.push(b[i]);
            i += 1;
        }
    }
    String::from_utf8(out).ok()
}

fn host_ok(req: &Request<Incoming>, port: u16) -> bool {
    let hosts: Vec<_> = req.headers().get_all(header::HOST).iter().collect();
    if hosts.len() != 1 {
        return false;
    }
    let h = hosts[0].to_str().unwrap_or("").to_ascii_lowercase();
    h == format!("127.0.0.1:{port}") || h == format!("localhost:{port}")
}

async fn serve_static(cfg: &Config, req: &Request<Incoming>) -> Response<Body> {
    if req.method() != hyper::Method::GET && req.method() != hyper::Method::HEAD {
        return full(StatusCode::METHOD_NOT_ALLOWED, "method not allowed");
    }
    let Some(mut path) = resolve(&cfg.web_root, req.uri().path()) else {
        return full(StatusCode::BAD_REQUEST, "bad path");
    };
    if path.is_dir() {
        path.push("index.html");
    }
    if !path.is_file() {
        // single-page app: unknown routes without an extension get index.html
        if Path::new(req.uri().path()).extension().is_none() {
            path = cfg.web_root.join("index.html");
        } else {
            return full(StatusCode::NOT_FOUND, "not found");
        }
    }
    match tokio::fs::read(&path).await {
        Ok(bytes) => {
            let mut r = Response::new(
                Full::new(Bytes::from(bytes))
                    .map_err(|n| match n {})
                    .boxed(),
            );
            let h = r.headers_mut();
            h.insert(header::CONTENT_TYPE, HeaderValue::from_static(mime(&path)));
            h.insert(
                header::CONTENT_SECURITY_POLICY,
                HeaderValue::from_static(CSP),
            );
            h.insert(
                "x-content-type-options",
                HeaderValue::from_static("nosniff"),
            );
            h.insert(
                header::REFERRER_POLICY,
                HeaderValue::from_static("no-referrer"),
            );
            h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-cache"));
            r
        }
        Err(_) => full(StatusCode::NOT_FOUND, "not found"),
    }
}

async fn proxy(cfg: &Config, mut req: Request<Incoming>) -> Response<Body> {
    let upstream =
        match tokio::net::TcpStream::connect((Ipv4Addr::LOCALHOST, cfg.upstream_port)).await {
            Ok(s) => s,
            Err(_) => {
                return full(
                    StatusCode::BAD_GATEWAY,
                    "the AeroForge service is not running",
                );
            }
        };
    let (mut sender, conn) =
        match hyper::client::conn::http1::handshake(TokioIo::new(upstream)).await {
            Ok(x) => x,
            Err(_) => {
                return full(
                    StatusCode::BAD_GATEWAY,
                    "the AeroForge service is not responding",
                );
            }
        };
    tokio::spawn(conn.with_upgrades());
    let wants_upgrade = req.headers().contains_key(header::UPGRADE);
    let client_upgrade = wants_upgrade.then(|| hyper::upgrade::on(&mut req));
    let path = req
        .uri()
        .path_and_query()
        .map(|p| p.as_str().to_string())
        .unwrap_or("/".into());
    *req.uri_mut() = match path.parse() {
        Ok(u) => u,
        Err(_) => return full(StatusCode::BAD_REQUEST, "bad path"),
    };
    let mut resp = match sender.send_request(req).await {
        Ok(r) => r,
        Err(_) => {
            return full(
                StatusCode::BAD_GATEWAY,
                "the AeroForge service closed the connection",
            );
        }
    };
    if resp.status() == StatusCode::SWITCHING_PROTOCOLS {
        if let Some(client_upgrade) = client_upgrade {
            let upstream_upgrade = hyper::upgrade::on(&mut resp);
            tokio::spawn(async move {
                if let (Ok(c), Ok(u)) = (client_upgrade.await, upstream_upgrade.await) {
                    let _ =
                        tokio::io::copy_bidirectional(&mut TokioIo::new(c), &mut TokioIo::new(u))
                            .await;
                }
            });
        }
    }
    resp.map(|b| {
        b.map_err(|e| Box::new(e) as Box<dyn std::error::Error + Send + Sync>)
            .boxed()
    })
}

async fn handle(cfg: Arc<Config>, req: Request<Incoming>) -> Result<Response<Body>, Infallible> {
    if !host_ok(&req, cfg.port) {
        return Ok(full(StatusCode::MISDIRECTED_REQUEST, "unexpected Host"));
    }
    let p = req.uri().path();
    if p == "/api" || p.starts_with("/api/") || p == "/openapi.json" {
        return Ok(proxy(&cfg, req).await);
    }
    Ok(serve_static(&cfg, &req).await)
}

/// Bind 127.0.0.1:`cfg.port` (fails if taken) and serve until the task is dropped.
pub async fn bind(cfg: Config) -> std::io::Result<(SocketAddr, tokio::task::JoinHandle<()>)> {
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, cfg.port)).await?;
    let addr = listener.local_addr()?;
    let cfg = Arc::new(Config {
        port: addr.port(),
        ..cfg
    });
    let task = tokio::spawn(async move {
        loop {
            let Ok((stream, _)) = listener.accept().await else {
                continue;
            };
            let cfg = cfg.clone();
            tokio::spawn(async move {
                let svc = service_fn(move |req| handle(cfg.clone(), req));
                let _ = hyper::server::conn::http1::Builder::new()
                    .serve_connection(TokioIo::new(stream), svc)
                    .with_upgrades()
                    .await;
            });
        }
    });
    Ok((addr, task))
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    async fn raw(port: u16, request: &str) -> String {
        let mut s = tokio::net::TcpStream::connect(("127.0.0.1", port))
            .await
            .unwrap();
        s.write_all(request.as_bytes()).await.unwrap();
        let mut buf = Vec::new();
        let _ =
            tokio::time::timeout(std::time::Duration::from_secs(5), s.read_to_end(&mut buf)).await;
        String::from_utf8_lossy(&buf).into_owned()
    }

    /// Fake service: records the request head; answers 101 + echo for upgrades, else 200.
    async fn fake_upstream() -> (u16, tokio::sync::mpsc::UnboundedReceiver<String>) {
        let l = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = l.local_addr().unwrap().port();
        let (tx, rx) = tokio::sync::mpsc::unbounded_channel();
        tokio::spawn(async move {
            loop {
                let (mut s, _) = l.accept().await.unwrap();
                let tx = tx.clone();
                tokio::spawn(async move {
                    let mut buf = vec![0u8; 8192];
                    let n = s.read(&mut buf).await.unwrap();
                    let head = String::from_utf8_lossy(&buf[..n]).into_owned();
                    tx.send(head.clone()).unwrap();
                    if head.to_ascii_lowercase().contains("upgrade: websocket") {
                        s.write_all(b"HTTP/1.1 101 Switching Protocols\r\nupgrade: websocket\r\nconnection: upgrade\r\nsec-websocket-protocol: aeroforge.v1\r\n\r\n").await.unwrap();
                        let mut b = [0u8; 5];
                        s.read_exact(&mut b).await.unwrap();
                        s.write_all(&b).await.unwrap(); // echo
                    } else {
                        s.write_all(
                            b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\nconnection: close\r\n\r\nok",
                        )
                        .await
                        .unwrap();
                    }
                });
            }
        });
        (port, rx)
    }

    #[test]
    fn serves_static_proxies_api_and_websocket_and_refuses_bad_hosts() {
        let rt = tokio::runtime::Builder::new_multi_thread()
            .worker_threads(2)
            .enable_all()
            .build()
            .unwrap();
        rt.block_on(async {
            let web = tempfile::tempdir().unwrap();
            std::fs::write(web.path().join("index.html"), "<html>ide</html>").unwrap();
            std::fs::create_dir(web.path().join("assets")).unwrap();
            std::fs::write(web.path().join("assets/app.js"), "x()").unwrap();
            let (up, mut seen) = fake_upstream().await;
            let (addr, _task) = bind(Config { web_root: web.path().into(), upstream_port: up, port: 0 })
                .await
                .unwrap();
            let p = addr.port();
            let host = format!("127.0.0.1:{p}");

            let r = raw(p, &format!("GET / HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n")).await;
            assert!(r.starts_with("HTTP/1.1 200") && r.ends_with("<html>ide</html>"), "{r}");
            assert!(r.to_ascii_lowercase().contains("frame-ancestors 'none'"));
            let r = raw(p, &format!("GET /assets/app.js HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n")).await;
            assert!(r.contains("text/javascript") && r.ends_with("x()"));
            let r = raw(p, &format!("GET /projects/demo HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n")).await;
            assert!(r.ends_with("<html>ide</html>"), "SPA fallback");
            for bad in ["/../secret", "/%2e%2e/secret", "/assets/..%2f..%2fsecret"] {
                let r = raw(p, &format!("GET {bad} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n")).await;
                assert!(!r.starts_with("HTTP/1.1 200"), "{bad}: {r}");
            }
            // DNS rebinding: any other Host is refused before reaching the service
            let r = raw(p, "GET /api/projects HTTP/1.1\r\nHost: evil.example:47611\r\nConnection: close\r\n\r\n").await;
            assert!(r.starts_with("HTTP/1.1 421"), "{r}");

            // HTTP proxy keeps Host, Origin and Authorization unchanged
            let r = raw(p, &format!("GET /api/projects?x=1 HTTP/1.1\r\nHost: {host}\r\nOrigin: http://127.0.0.1:47611\r\nAuthorization: Bearer T\r\nConnection: close\r\n\r\n")).await;
            assert!(r.starts_with("HTTP/1.1 200") && r.ends_with("ok"), "{r}");
            let head = seen.recv().await.unwrap().to_ascii_lowercase();
            assert!(head.starts_with("get /api/projects?x=1 http/1.1"), "{head}");
            assert!(head.contains(&format!("host: {host}")));
            assert!(head.contains("origin: http://127.0.0.1:47611"));
            assert!(head.contains("authorization: bearer t"));

            // WebSocket upgrade passthrough with the token subprotocol
            let mut s = tokio::net::TcpStream::connect(("127.0.0.1", p)).await.unwrap();
            s.write_all(format!("GET /api/events?since=0 HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: aeroforge.v1, aeroforge.token.T\r\n\r\n").as_bytes()).await.unwrap();
            let mut buf = vec![0u8; 1024];
            let n = s.read(&mut buf).await.unwrap();
            let resp = String::from_utf8_lossy(&buf[..n]).to_ascii_lowercase();
            assert!(resp.starts_with("http/1.1 101"), "{resp}");
            let head = seen.recv().await.unwrap().to_ascii_lowercase();
            assert!(head.contains("sec-websocket-protocol: aeroforge.v1, aeroforge.token.t"));
            s.write_all(b"hello").await.unwrap();
            let mut echo = [0u8; 5];
            s.read_exact(&mut echo).await.unwrap();
            assert_eq!(&echo, b"hello");
        });
    }

    #[test]
    fn resolve_refuses_traversal() {
        let root = Path::new("/srv/web");
        assert_eq!(
            resolve(root, "/a/b.js"),
            Some(PathBuf::from("/srv/web/a/b.js"))
        );
        assert_eq!(resolve(root, "/../x"), None);
        assert_eq!(resolve(root, "/%2e%2e/x"), None);
        assert_eq!(resolve(root, "/a%5c..%5cx"), None);
        assert_eq!(resolve(root, "/%zz"), None);
    }
}
