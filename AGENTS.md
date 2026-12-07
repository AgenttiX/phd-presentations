# AGENTS.md

## Repository description
This repository contains the presentation slides and abstracts for the PhD of Mika Mäki on
Searching stochastic backgrounds in LISA data for signals from a phase transition in the early universe,
2025-2027.
- [ORCID](https://orcid.org/0000-0001-8162-7101)
- Research group: Computational Field Theory group (CFT), University of Helsinki
- PhD supervisors: David Weir and Mark Hindmarsh

## Code structure
- Each presentation is in its own directory with the naming convention `./YEAR_CONFERENCE`
- The presentations are made with reveal.js, and the abstracts are in Markdown.
- `index.html` a list of the presentations with these links for each presentation, as available:
  conference website, abstract, slides, submission (=abstract submission) and contribution (=conference calendar page of the presentation).


## Relevant sources
- Mika's MSc thesis
  "The effect of sound speed on the gravitational wave spectrum of first order phase transitions in the early universe"
  is on arXiv as [arXiv:2511.20436](https://arxiv.org/abs/2511.20436).
  Its LaTeX source code and Python scripts may be available at `../msc-thesis2`.
- The physics is based on the Sound Shell Model by Mark Hindmarsh, which was published in
  [arXiv:1909.10040](https://arxiv.org/abs/1909.10040).
- A review of phase transitions in the early universe is provided by
  [arXiv:2008.09136](https://arxiv.org/abs/2008.09136).


## General instructions
- When producing a long response such as a list of improvements,
  also output it as a Markdown file in `./dev`.


## Mika's related repositories
If the repositories below are not available locally when you need them,
`git clone` them in the same parent directory as this repository using SSH.
You may edit the local copies as needed, if no other agent sessions are currently working on them,
and if they don't have large uncommitted changes.
This includes the repositories marked with "don't commit", just don't create Git commits in them.

- [1st scientific article: PTPlot & PTtools](https://github.com/AgenttiX/ptplot-pttools-paper): `../ptplot-pttools-paper` (don't commit)
- [Linux scripts](https://github.com/AgenttiX/linux-scripts): `../linux-scripts`
  - Generic scripts go here.
- [Master's thesis](https://github.com/AgenttiX/msc-thesis2): `../msc-thesis2` (don't commit)
  - Title: The effect of sound speed on the gravitational wave spectrum of first order phase transitions in the early universe
  - The PhD is a direct continuation of this.
- [PhD research](https://github.com/AgenttiX/phd-research): `../phd-research`
  - Private repository for Mika's PhD research: literature, notes, code etc.
  - Use `../phd-research/literature/` as the primary source for articles.
- [PhD thesis](https://github.com/AgenttiX/phd-thesis): `../phd-thesis` (don't commit)
  - This is an empty LaTeX template for now (article-based thesis format).
- [ProtoLab](https://gitlab.esa.int/lisa-sgs/sys/protolab): `../protolab`
  - Side project: container-based development environment for LISA DDPC scientists.
  - For `git clone`, use HTTPS with personal access token (PAT) instead of SSH.
- [PTtools](https://github.com/CFT-HY/pttools): `../pttools`
  - Use `dev` branch. Ask before committing, and don't set Co-Authored-By, as disabled in `../pttools/.claude/settings.json`.
  - Use the uv-managed virtualenv at `../pttools/.venv` to test local PTtools changes
    (this repository's `.venv` has the PTtools commit pinned by PTPlot)
- [PTPlot](https://github.com/CFT-HY/PTPlot): `../PTPlot`
  - Use `mika-dev` branch. Ask before committing, and don't set Co-Authored-By, as disabled in `../PTPlot/.claude/settings.json`.
  - Installed in editable mode in this repository's `.venv`; `../PTPlot/.venv` also works
