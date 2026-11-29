# Waterboyz Tribe Tracker

A page for the tribe: where the survivors, tames, cryopods and rafts are on our ARK: Survival Ascended server.

- `build.py` downloads the newest world save over FTP, reads it, and writes `site/data.json`.
- `.github/workflows/update.yml` runs that on a timer and publishes `site/` with GitHub Pages.
- `site/` is the page itself. The map picture is our own, drawn from creature positions in the save.

FTP details are stored as repository secrets (`FTP_HOST`, `FTP_PORT`, `FTP_USER`, `FTP_PASS`) and never appear in this repository.
