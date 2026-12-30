# Internal recipe. Use just build-cached so the build lock spans both compilers.
set unstable
set lists

[cache(inputs=split(`python3 -B -m tools.kotlin --inputs`, "\n"), outputs=['out/daemon/ijctl-daemon.jar', 'out/daemon/ijctl-daemon.lock'])]
[script]
daemon:
    python3 -B -m tools.kotlin
