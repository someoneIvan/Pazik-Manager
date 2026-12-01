# Icons

- `app.png` — application / window / taskbar icon.
- `ui/` — small SVG assets referenced from the generated QSS
  (`check.svg` for checked boxes, `chevron_down_*.svg` for combo/date arrows).
- All interface icons (sidebar, toolbar, viewer) are drawn in code with
  QPainter — see `ui/icons.py` — so they stay crisp at any DPI and follow the
  active light/dark palette.
- Additional raster icons are optional and can be loaded through
  `ui.theme.IconProvider`.