# Icons

- `app.png` — application / window / taskbar icon.
- `yandex_logo_ru.png` — official Russian Yandex logo from the Tiles API
  package (https://yandex.ru/maps-api/docs/tiles-api/index.html); shown in the
  corner of every Yandex map.
- `ui/` — small SVG assets referenced from the generated QSS
  (`check.svg` for checked boxes, `chevron_down_*.svg` for combo/date arrows).
- All interface icons (sidebar, toolbar, viewer) are drawn in code with
  QPainter — see `ui/icons.py` — so they stay crisp at any DPI and follow the
  active light/dark palette.
- Additional raster icons are optional and can be loaded through
  `ui.theme.IconProvider`.
