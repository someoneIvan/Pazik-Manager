# Fonts

This folder ships **IBM Plex Sans** (SIL Open Font License 1.1) as the UI
typeface — a neutral grotesque with full Cyrillic coverage and a calm,
highly legible texture across captions, metadata and headings.

The two variable files cover the whole family:

- `IBMPlexSans-Variable.ttf` — upright, weights 100–700 (width 75–100)
- `IBMPlexSans-Italic-Variable.ttf` — italic, weights 100–700

Because they are variable fonts, Qt resolves `font-weight: 300…700` to real
instances instead of synthesising a fake bold.

Any `.ttf` / `.otf` placed here is registered automatically at startup via
`QFontDatabase.addApplicationFont`.

Licensing:
- IBM Plex Sans: SIL Open Font License 1.1 (`LICENSE-IBMPlexSans.txt`)
