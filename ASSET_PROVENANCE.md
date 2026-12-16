# R5.4.5 source-candidate asset provenance review

This is a historical source-tree provenance assessment, not a legal ownership opinion. The later reported consent is recorded in PUBLICATION_CONSENT_RECORD.md; the original per-file provenance assessment is preserved as historical evidence.
Per-file paths, sizes, SHA-256, evidence, proposed license and disposition
are recorded in `ASSET_PROVENANCE.csv` in the candidate (source-tree path:
`packaging/R5.4.5_SOURCE_ASSET_PROVENANCE.csv`).

## Findings

| Resource set | Count | Source evidence | Declared/applicable license | Candidate decision |
|---|---:|---|---|---|
| `assets/styles/*.qss` | 2 | Elowen-specific selectors/tokens loaded by `ThemeManager`; project progress records later visual revisions, and `OPENCODE_PROGRESS.md` records OpenCode-assisted UI changes. No `@import`, remote URL or upstream stylesheet reference found. No record identifies the initial individual author. | No per-file license header. Proposed GPL-3.0-or-later only after both holders sign. | Restore to private review candidate; mark authorization pending. |
| `assets/languages/{es,en}.json` and `report_{es,en}.json` | 4 | Elowen-specific keys consumed by language/report code; progress records catalog changes. No external catalog or source URL found. Logs do not identify original translators or which strings were AI-assisted. | No per-file license header. Proposed GPL-3.0-or-later only after both holders sign. | Restore to private review candidate; mark authorization pending. |
| `assets/icons/*.svg` | 44 | Exact 44 filenames match `create_assets.py`: 14 inline icon path sets × 3 color variants, plus the botanical mark and Elowen logo. The SVGs contain no external `href`, image, or remote resource reference. No per-path author or tool prompt record was found. | No per-file license header. Proposed GPL-3.0-or-later only after both holders sign. | Restore to private review candidate; mark authorization pending. Include `create_assets.py` as generation source. |
| `assets/icons/elowen.ico` | 1 | Valid ICO container header only. No source image, conversion script, creator, license or export record found. Its timestamp is not authorship evidence. | Undetermined; no license assigned. | Keep out of candidate and request human review or documented recreation. |
| `assets/fonts/Elowen-DejaVuSans*.ttf` | 2 | Existing DejaVu license accompanies both files. | DejaVu/Bitstream Vera notice in `assets/fonts/LICENSE_DEJAVU.txt`. | Already included in candidate with notice. |
| `assets/cartography/natural-earth-5.1.2/*` | 5 | Bundled layer README identifies Natural Earth v5.1.2 and hashes. | Public domain per bundled Natural Earth license. | Already included with license/provenance. |

## Codex/OpenCode and historical records

`OPENCODE_PROGRESS.md` records UI work involving `forensic_studio.qss` and the
ES/EN catalogs, including file hashes at that point. `EXTENSIONS_PROGRESS.md`
records later visual/catalog edits and identifies `create_assets.py` as the
source generator. These records establish project-specific development and
tool-assisted edits, but do **not** establish who originally authored every
QSS rule, translation or SVG path, nor do they preserve a per-resource AI
prompt/acceptance grant. `GIT_STATE.txt` is a status snapshot, not commit
history; this checkout has no `.git` directory. Do not infer authorship from
timestamps or tool use alone.

Static scans found no external imports/URLs in the QSS, catalogs or SVGs. Font
family names such as Segoe UI and Georgia refer to host fonts; no such font
files are bundled in this asset set. No separate external icon pack or stock
art attribution was identified. This finding does not resolve the ICO's
origin.

## Approval and functional impact

The QSS, four catalogs, 44 generated SVGs and generator are back in the local
source-candidate folder for rightsholder review under the proposed license;
they are not authorized for publication until both holders sign
`AUTHOR_ASSET_RIGHTS_DECLARATION_TEMPLATE.md`. The ICO remains excluded. The
source application can select `elowen_logo.svg` through the existing fallback,
and the bilingual catalogs and light/dark QSS resources are present. Static
inspection only: no startup or GUI test was run. The ICO-specific multi-size
Windows icon test/acceptance remains unavailable until that file's rights are
resolved or an authorized ICO is produced.
