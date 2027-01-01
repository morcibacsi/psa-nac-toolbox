# App service

`src/` contains the service and its host tests. The URL reader is in
`src/urlpsa/`. The standalone HTML loader lives in `share/appserver/`,
and the [settings page](../../webapp/README.md) supplies the JavaScript.
See the [service design](../../../docs/development/WEBAPP_ROADMAP.md)
and [package contents](app.toml). `share/appserver/settings` describes the
App service's one switch, phone access to the settings page
([guide](../../../docs/guides/NAC_PAGE_ON_PHONE.md)).
`share/appserver/nacdump.sh` and `nacdump-job.sh` make a dump of the NAC for the PSA
NAC Emulator on a USB drive (`src/dump.h`). NAC Manager runs the second one too, and
`manager/tests/test_emulator_dump.py` tests both.
