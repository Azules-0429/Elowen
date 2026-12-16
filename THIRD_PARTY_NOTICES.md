# Third-party notices — Elowen source candidate

Elowen is an independent academic project and is not affiliated with WhatsApp
or Meta. Original Elowen source is declared under GNU GPL-3.0-or-later. The
short `LICENSE` retains that declaration; the complete GPL-3.0 text is at
`LICENSES/GPL-3.0.txt`. The scope of reported approval is documented in PUBLICATION_CONSENT_RECORD.md.

## GNU license texts included

Four complete GNU texts are included under `LICENSES/gnu/`; the GPL-3.0 text
is also provided at `LICENSES/GPL-3.0.txt`. SHA-256 values below are the
provided values verified against the files before staging:

| File | SHA-256 | Canonical source |
|---|---|---|
| GPL-2.0 | `edaef632cbb643e4e7a221717a6c441a4c1a7c918e6e4d56debc3d8739b233f6` | <https://www.gnu.org/licenses/old-licenses/gpl-2.0.txt> |
| GPL-3.0 | `3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986` | <https://www.gnu.org/licenses/gpl-3.0.txt> |
| LGPL-2.1 | `20e50fe7aae3e56378ebf0417d9de904f55a0e61e4df315333e632a4d3555d95` | <https://www.gnu.org/licenses/old-licenses/lgpl-2.1.txt> |
| LGPL-3.0 | `e3a994d82e644b03a792a930f574002658412f62407f5fee083f2555c5f23118` | <https://www.gnu.org/licenses/lgpl-3.0.txt> |

These reference texts do not claim that Elowen's source or its dependencies
are licensed under all four licenses.

## Python dependencies

Runtime versions are pinned in `requirements-source.txt`. Collected package
license texts are in `LICENSES/third-party/`; package-specific terms remain
applicable. The source repository does not include Python wheels or native
DLLs. Installing dependencies downloads them from the user's configured
package index. PyAV 19.0.2's Windows wheel provenance and its vendored FFmpeg,
x264 and x265 licensing need separate review before redistributing that wheel
or any application binary.

## Bundled data and fonts

- Natural Earth v5.1.2 map data: public domain under its included `LICENSE.md`
  and `README.md`.
- DejaVu Sans fonts: see `assets/fonts/LICENSE_DEJAVU.txt`.

The Elowen SVG icons, language catalogs and QSS styles are project-specific
resources included within the reported consent; see `ASSET_PROVENANCE.md`. The original `elowen.ico` is omitted
because its source and rights are not established.

No Qt/PySide6 or FFmpeg binary is bundled in this source-only candidate.


## Academic documentation and screenshot materials

The visual guide, user/install manual PDFs and DOCX protocol, and the 16 screenshots were supplied in the academic documentation bundle. The included screenshot inventory records their file hashes and descriptions. No separate upstream license or signed author-rights declaration was supplied for these materials; this candidate does not assert a license for them. Their inclusion for academic demonstration follows the reported consent; no independent determination of rights is made. The synthetic H.264 demo archive is not included.
