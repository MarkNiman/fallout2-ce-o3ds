"""Compatibility command for the 200/300/500/1000 pps sweep, now automated.

Use the v0.2 Auto Wi-Fi suite on the console. Each requested rate is tested
with both receive methods. The old v0.1 network mode remains in network.py.
"""
import sys
from suite import main


if __name__ == "__main__":
    if "--pps" not in sys.argv and not any(a.startswith("--pps=") for a in sys.argv):
        sys.argv.extend(["--pps", "200", "300", "500", "1000"])
    main()
