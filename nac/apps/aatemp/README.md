# Outside temperature in Android Auto

A small dark box with the outside temperature over Android Auto. One switch (`ENABLED` in
[`aatemp.conf`](etc/aatemp.conf)) on every NAC; where the box is drawn depends on the screen:

- **800x480:** in Android Auto's own window, by [`67-aatemp.sh`](start.d/67-aatemp.sh), which also reads
  the NAC's own temperature, unit and ice warning, and checks them against the car's CAN frame `0x0F6`
  (through the App service).
- **1920x720 with [full screen](../aafs/README.md):** by the NAC's left side column, which full screen
  hides: its script loads [`column.qml`](share/aatemp/column.qml). The NAC's own values and unit.
- **1920x720 without full screen:** nothing, the side column shows the temperature.

See the [notes](../../../docs/research/AA_FULLSCREEN.md#the-outside-temperature-over-android-auto-2026-12-31)
and [package contents](app.toml).
