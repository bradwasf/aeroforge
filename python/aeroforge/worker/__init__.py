"""Remote compute worker (``aeroforge-worker``, ARCHITECTURE §8). **Experimental.**

Content-addressed job specs in, content-addressed results with provenance out, over the
worker's stdin/stdout: locally a child process, remotely through SSH. It never opens a
network socket. See ``docs/execution/worker.md``, :mod:`.protocol`, :mod:`.server` and
:mod:`.client`.
"""
