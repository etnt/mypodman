#!/usr/bin/env bash
set -euo pipefail

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
IMAGE=${SANDBOX_IMAGE:-localhost/debian-dev-sandbox:latest}
NAME="mypodman-gvs-runtime-test-$$"

cleanup() {
    podman rm -f "$NAME" >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

PACKAGE=$(podman run --rm --network none --user 1000:1000 \
    -e PI_CODING_AGENT_DIR=/var/lib/sandbox/pi-agent \
    "$IMAGE" python3 -c '
        import runpy
        from pathlib import Path
        namespace = runpy.run_path("/usr/local/lib/sandbox/configure_gvs_tools.py")
        packages = namespace["find_packages"](Path("/var/lib/sandbox/pi-agent"))
        if len(packages) != 1:
            raise SystemExit(f"Expected one pi-gvs5h package, found {len(packages)}")
        print(packages[0])
    ')

podman run --name "$NAME" --network none --user 1000:1000 \
    -e PI_CODING_AGENT_DIR=/var/lib/sandbox/pi-agent \
    -e PACKAGE="$PACKAGE" \
    -v "$ROOT/sandbox/tests/gvs_worker_runtime.mjs:$PACKAGE/runtime-test.mjs:ro" \
    "$IMAGE" bash -c '
        set -euo pipefail
        pkg=$PACKAGE
        pi_root=/opt/pi/lib/node_modules/@earendil-works/pi-coding-agent
        mkdir -p "$pkg/node_modules/@earendil-works"
        ln -s "$pi_root" "$pkg/node_modules/@earendil-works/pi-coding-agent"
        ln -s "$pi_root/node_modules/@earendil-works/pi-ai" "$pkg/node_modules/@earendil-works/pi-ai"
        ln -s "$pi_root/node_modules/typebox" "$pkg/node_modules/typebox"
        cd "$pkg"
        node runtime-test.mjs
    '
