//! Independent verification of the service port choice (docs/modules/desktop.md, "How it
//! runs" step 4): the preferred port when it is free; otherwise a free loopback port; a
//! fallback that worked before is tried first; a port a failed start already tried is never
//! offered again; only valid (unprivileged, non-preferred) ports are remembered.
//!
//! Each test holds its own listeners on 127.0.0.1 to make a port busy. Expectations were
//! committed before these tests ran.

use std::net::{Ipv4Addr, TcpListener};

use aeroforge_desktop::service::{choose_port_from, port_free, port_in_use};

/// A port the system hands out, then held busy by the returned listener.
fn busy() -> (TcpListener, u16) {
    let l = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
    let p = l.local_addr().unwrap().port();
    (l, p)
}

/// A port the system hands out and that is free again on return.
fn free() -> u16 {
    let (l, p) = busy();
    drop(l);
    p
}

#[test]
fn g1a_a_free_preferred_port_is_chosen() {
    let p = free();
    assert_eq!(choose_port_from(p, None, &[]), Some(p));
}

#[test]
fn g1b_a_busy_preferred_port_gives_another_free_loopback_port() {
    let (_hold, p) = busy();
    for _ in 0..20 {
        let q = choose_port_from(p, None, &[]).expect("a port");
        assert_ne!(q, p);
        assert!(!port_in_use(q), "{q} is in use");
        assert!(port_free(q), "{q} cannot be bound on 127.0.0.1");
    }
}

#[test]
fn g1c_a_remembered_fallback_is_tried_first_when_the_preferred_port_is_busy() {
    let (_hold, p) = busy();
    let r = free();
    assert_eq!(choose_port_from(p, Some(r), &[]), Some(r));
}

#[test]
fn g1d_the_preferred_port_wins_over_a_remembered_fallback_when_free() {
    let p = free();
    let r = free();
    assert_eq!(choose_port_from(p, Some(r), &[]), Some(p));
}

#[test]
fn g1e_a_busy_or_invalid_remembered_port_is_not_used() {
    let (_hold, p) = busy();
    let (_hold_r, r) = busy();
    let q = choose_port_from(p, Some(r), &[]).unwrap();
    assert!(q != p && q != r);
    // privileged and preferred values are never a fallback
    for bad in [80u16, 1023, p] {
        let q = choose_port_from(p, Some(bad), &[]).unwrap();
        assert!(q != bad, "{bad} was chosen");
    }
}

#[test]
fn g1f_ports_a_failed_start_tried_are_never_offered_again() {
    let p = free();
    let r = free();
    // both free, but both already tried
    for _ in 0..20 {
        let q = choose_port_from(p, Some(r), &[p, r]).unwrap();
        assert!(q != p && q != r, "{q} was already tried");
        assert!(port_free(q));
    }
}
