# Supported LaTeX

latex2word converts what Pandoc's LaTeX reader understands, extended by staged rewrites and Lua filters. It is not a
TeX engine: macros are expanded only as far as Pandoc expands `\newcommand`, and local `.sty`/`.cls` files are
staged but not executed. Anything that would lose text is reported (`L2W-E-TEX-001` and related diagnostics).

| Area | Supported | Caveats |
|---|---|---|
| Structure | `\chapter`…`\subsubsection`, starred variants, `\appendix`, `\label` | starred headings stay out of the TOC unless `\addcontentsline` adds them |
| Pagination | `\pagenumbering{gobble,roman,arabic}`, `\clearpage`, `\newpage`, `\null` blank pages, `titlepage` | Word decides the final page breaks |
| Contents | `\tableofcontents`, `\listoftables`, `\listoffigures`, tocloft `\newlistof` lists, `\addcontentsline` | generated as Word fields; Word fills in page numbers on field update |
| Math | inline and display math, `equation`, `align`, `gather`, `\eqref` | `subequations` and `\tag{text}` are supported; several numbered rows become one equation each; `\intertext` is an error |
| Tables | `tabular`, `tabularx`, `longtable` (`\endhead`, `\endfoot`, `\endlastfoot`), `\multicolumn`, booktabs, `\newcolumntype`, `array` column decorations | `\multirow` follows Pandoc's own table model; column widths are recomputed for the page or column; partial rules (`\cline`, `\cmidrule`) are drawn under the row above; other borders come from the profile |
| Figures | `\includegraphics` (PDF, SVG, PNG/JPG), TikZ, circuitikz, pgfplots with external data files, `\resizebox` around figures; PDF/PNG/JPG graphics inside a TikZ drawing (an annotated photo or board view: PNG/JPG embedded in the SVG with their own bytes) | sub-figures (`subfigure`), `scale` and `angle` (multiples of 90) are supported; EPS/TIFF are reported, not converted; macros a drawing uses must be defined in the main preamble, not only in a local `.sty` ([known limitations](known-limitations.md)) |
| Units | siunitx: `\SI`, `\qty`, `\si`, `\unit`, `\num`, `\SIrange`, `\qtyrange`, `\numrange`, lists, `\ang`, `\sisetup`, `\DeclareSIUnit` | unknown unit macros are left untouched and reported |
| References | `\ref`, `\eqref`, `\autoref`, `\cref`, `\Cref` (ranges and lists), hyperref links | `\nameref`, `\pageref` are supported; numbers of figures, tables and equations are Word fields |
| Floats and theorems | captions of `lstlisting`, `algorithm` (algorithmic, algpseudocode), `sidewaystable`/`sidewaysfigure`; `\newtheorem` numbering | `wrapfigure`, `wraptable`, `SCfigure` and `SCtable` become ordinary floats; `subtable`, `algorithm2e` and captions in unknown floats are errors |
| Page and colour | `landscape`; `\textcolor`, `\color`, `\colorbox` | an unresolvable colour is reported and ignored |
| Citations | `\cite`, `\citep`, `\citet`, `\autocite`, `\parencite`, `\textcite`, `\citeauthor`, `\citeyear`, `\footcite`, `\cites`, `\nocite`; BibTeX/biblatex files; inline `thebibliography` | formatting follows the CSL style, not the biblatex style |
| Front matter | `\title`, `\author`, abstract, keywords (profile metadata adapters); title pages with `\tiny`…`\Huge` groups, literal `\vspace`, `\hrulefill` lines | `\vspace` with non-literal lengths is ignored with a warning |
| Notes | paragraph-level note groups or note macros attached to figures and tables (size and alignment declarations) | only inside floats or directly after a table |
| Text | emphasis, fonts, footnotes, lists, `center`, quotes, `\url`/`\href` | arbitrary programmable macros and conditionals are not evaluated |

The `inspect` command lists what a project uses; `build` writes `transformations.json` (every staged-copy edit) and
the diagnostics explain anything that was not converted.
