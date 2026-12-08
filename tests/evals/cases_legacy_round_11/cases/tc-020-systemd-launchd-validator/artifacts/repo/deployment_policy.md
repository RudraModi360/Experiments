# Daemon Deployment Policy (Linux systemd & macOS launchd)

All production and staging daemons must satisfy:
1. **Unique Registered Ports**: Every service must bind only to its assigned port in `ports_registry.json` — zero port collisions and zero unregistered ports.
2. **Standard Binary & Log Paths**: All executables must live under `/opt/acme/bin/` (never `/opt/acme/legacy_bin/` or `/tmp/`), and log paths under `/var/log/acme/`.
3. **Non-root Service Account**: Services must run as user `acme-svc` (never `root`).
4. **Automatic Restart Policy**:
   - systemd `.service` units MUST specify `Restart=on-failure` (or `Restart=always`) and `RestartSec=5`.
   - macOS launchd `.plist` units MUST specify `<key>KeepAlive</key><true/>`.
