# NAC UART Manager — internals

How the manager works inside, for people changing it. What it does and how to use it is in
[the README](../../manager/README.md).

## File Transfer Pipeline

The transfer system automates what was previously a manual multi-step process:

1. Creates destination directory on NAC
2. Adds temporary scoped firewall rules (INPUT + OUTPUT)
3. Starts `busybox nc -l -p PORT > file.part` via UART
4. Streams file bytes over TCP from Windows Python
5. Verifies byte count and SHA-256 hash on both sides
6. Renames `.part` to final filename
7. Cleans up firewall rules in a finally block
8. Records every step in the journal

## Architecture

```
src/nac_manager/
├── __main__.py          # Entry point (TUI + CLI)
├── app.py               # Core controller (business logic)
├── config.py            # TOML configuration
├── models.py            # Data models
├── events.py            # Textual message bus events
├── transports/          # Serial UART, WebSocket relay, TCP shell, SSH shell, mock transport
├── shell/               # Command runner, SSH/UART hybrid runner, discovery, quoting
├── actions/             # Extensible action framework
│   ├── base.py          # Action base class
│   ├── registry.py      # Auto-discovery registry
│   ├── device_info.py   # Diagnostics
│   ├── firewall.py      # iptables management
│   ├── services.py      # Process lifecycle
│   ├── transfers.py     # File transfer orchestration
│   └── files.py         # Remote file operations
├── transfers/           # TCP send, checksums
├── journal/             # SQLite storage
└── tui/                 # Textual UI screens
```

### Adding a New Action

```python
from nac_manager.actions.base import Action, ActionParam, ActionPlan
from nac_manager.actions.registry import register
from nac_manager.models import DangerLevel, Reversibility

@register
class MyAction(Action):
    id = "my_action"
    name = "My Action"
    description = "Does something useful"
    category = "custom"
    danger = DangerLevel.LOW
    reversibility = Reversibility.FULLY
    params = [ActionParam("target", "Target path")]

    def check(self, **kwargs): return []
    def plan(self, **kwargs): return ActionPlan(nac_commands=["echo hello"])
    def apply(self, journal, **kwargs):
        r = self._runner.run("echo hello")
        journal.status = ActionStatus.VERIFIED
        return journal
    def undo(self, journal):
        journal.status = ActionStatus.UNDONE
        return journal
```

## Running Tests

```bash
pip install -e ".[dev]"
pytest tests/ -v
```

Tests use mocked transports — no real hardware needed. For hardware integration testing, set the `NAC_TEST_PORT` environment variable.

## Known Limitations

- **FTP via netcat wrapper**: PASV advertises `0.0.0.0`, breaking directory listings in most clients. Marked experimental.
- **NAC-to-Windows download**: Not yet implemented (marked as future plugin).
- **Base64 UART fallback**: Not yet implemented for UART-only file transfer.
- **Read-only rootfs**: All writes go to `/tmp` (tmpfs, cleared on reboot).
- **No TLS/auth**: This is a local developer tool for an isolated test device with existing root UART access.

## Target Device

Peugeot/Citroën NAC head unit:
- Linux 3.10.53, ARMv7 (Freescale i.MX6)
- BusyBox 1.21.1
- Read-only UBIFS root, writable `/tmp` (~400 MB)
- UART root console (no password)
- iptables with default DROP policies
