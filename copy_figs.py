#!/usr/bin/env python3
"""Copy figures from the PTtools & PTPlot repositories.

The figures are taken from the latest nightly runs in pttools/docs/nightly/fig/ and PTPlot/docs/nightly/fig/.
If a figure is not in the latest run, e.g. because the run failed before creating it,
it is taken from the latest earlier run that has it, with a warning.
The figures are copied in all the formats available in the source repositories,
including the interactive HTML figures of PTPlot, if they are available.
Each format has its own subdirectory, e.g. fig/svg/ and fig/png/.
The slides use the SVG figures, and only fig/svg/ is committed to Git.
"""

import pathlib
import re
import shutil
import sys

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
GIT_DIR = SCRIPT_DIR.parent
FIG_DIR = SCRIPT_DIR / "fig"
PTTOOLS_NIGHTLY_DIR = GIT_DIR / "pttools" / "docs" / "nightly" / "fig"
PTPLOT_NIGHTLY_DIR = GIT_DIR / "PTPlot" / "docs" / "nightly" / "fig"

#: The name of the figure directory of a nightly run,
#: e.g. fig_2026-10-24, or fig_2026-10-24_2 for a second run on the same day
RUN_DIR_PATTERN = re.compile(r"fig_(\d{4}-\d{2}-\d{2})(?:_(\d+))?")


def nightly_dirs(nightly_dir: pathlib.Path) -> list[pathlib.Path]:
    """Get the figure directories of the nightly runs from the latest to the oldest.

    :param nightly_dir: The directory of the figure directories of the nightly runs of a repository
    """
    runs = [
        ((match[1], int(match[2] or 1)), path)
        for path in nightly_dir.glob("fig_*")
        if path.is_dir() and (match := RUN_DIR_PATTERN.fullmatch(path.name))
    ]
    if not runs:
        raise FileNotFoundError(f"No nightly runs were found in {nightly_dir}")
    return [path for _, path in sorted(runs, reverse=True)]


PTTOOLS_FIG_DIRS: list[pathlib.Path] = nightly_dirs(PTTOOLS_NIGHTLY_DIR)
PTPLOT_FIG_DIRS: list[pathlib.Path] = nightly_dirs(PTPLOT_NIGHTLY_DIR)

#: Figures as (source directories, source name, target name) or (source directories, source name).
#: If the target name is omitted, it is the source name without its subdirectory.
#: The source name can include a subdirectory within the format directories, e.g. "singlets/fig_name".
FIGURES: list[tuple[list[pathlib.Path], str] | tuple[list[pathlib.Path], str, str]] = [
    (PTTOOLS_FIG_DIRS, "const_cs_gw", "const_cs_gw_v2"),
    (PTTOOLS_FIG_DIRS, "const_cs_gw_1", "const_cs_gw_1_v2"),
    (PTTOOLS_FIG_DIRS, "const_cs_gw_2", "const_cs_gw_2_v2"),
    (PTTOOLS_FIG_DIRS, "const_cs_gw_omgw0_1", "const_cs_gw_omgw0_1_v2"),
    (PTTOOLS_FIG_DIRS, "const_cs_gw_omgw0_2", "const_cs_gw_omgw0_2_v2"),
    (PTTOOLS_FIG_DIRS, "const_cs_gw_v", "const_cs_gw_v_v2"),
    (PTTOOLS_FIG_DIRS, "const_cs_gw_v_1", "const_cs_gw_v_1_v2"),
    (PTTOOLS_FIG_DIRS, "const_cs_gw_v_2", "const_cs_gw_v_2_v2"),
    (PTTOOLS_FIG_DIRS, "low_k"),
    (PTTOOLS_FIG_DIRS, "solution_types"),
    (PTTOOLS_FIG_DIRS, "ssm_process"),
    # (PTTOOLS_FIG_DIRS, "suppression_no_hybrids_extended_cropped", "suppression_no_hybrids_ext_cropped_v2"),
    (PTPLOT_FIG_DIRS, "singlets/singlet_jonathan_chrw25_deflagration_ps_paper"),
    (PTPLOT_FIG_DIRS, "singlets/singlet_jonathan_chrw25_detonation_ps_paper"),
    # The engines were formerly called "bpl" (CosWG20bpl) and "dbpl" (GH21dbpl).
    (PTPLOT_FIG_DIRS, "singlets/singlet_jonathan_snr_alpha_beta_CosWG20bpl"),
    (PTPLOT_FIG_DIRS, "singlets/singlet_jonathan_snr_alpha_beta_GH21dbpl"),
    (PTPLOT_FIG_DIRS, "singlets/singlet_jonathan_snr_alpha_beta_ssm", "singlet_jonathan_snr_alpha_beta_ssm_v2"),
    (PTPLOT_FIG_DIRS, "singlets/singlet_jonathan_snr_histogram", "singlet_jonathan_snr_histogram_v2"),
]


def copy_fig(src_dirs: list[pathlib.Path], name: str, target_name: str | None = None) -> None:
    """Copy a figure in all the formats found in the per-format subdirectories of the first of src_dirs that has it.

    The figure is copied to fig/<format>/ without the subdirectory of the name.
    Formats that are not available for the figure, e.g. HTML for most figures, are skipped.

    :param src_dirs: The figure directories of the nightly runs from the latest to the oldest
    :param name: Name of the figure, optionally with a subdirectory within the format directories
    :param target_name: Name of the copied figure without the file extension.
        Defaults to the name of the figure without its subdirectory.
    """
    rel_path = pathlib.PurePosixPath(name)
    if target_name is None:
        target_name = rel_path.name
    for src_dir in src_dirs:
        sources = sorted(
            (fmt_dir.name, path)
            for fmt_dir in src_dir.iterdir() if fmt_dir.is_dir()
            for path in (fmt_dir / rel_path.parent).glob(f"{rel_path.name}.*") if path.stem == rel_path.name
        )
        if sources:
            break
    else:
        raise FileNotFoundError(
            f"Figure \"{name}\" was not found in any format in the nightly runs of {src_dirs[0].parent}")
    if src_dir != src_dirs[0]:
        print(
            f"Warning: figure \"{name}\" was not found in the latest nightly run {src_dirs[0]}. "
            f"Using the nightly run of {run_date(src_dir)} ({src_dir}).",
            file=sys.stderr,
        )
    for fmt, src in sources:
        target_dir = FIG_DIR / fmt
        target_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, target_dir / f"{target_name}{src.suffix}")
    print(f"{name} -> {target_name}: {', '.join(fmt for fmt, _ in sources)}")


def run_date(fig_dir: pathlib.Path) -> str:
    """Get the date of a nightly run from its figure directory.

    The run directories are named e.g. fig_2026-10-24, or fig_2026-10-24_2 for a second run on the same day.
    """
    return fig_dir.name.removeprefix("fig_")[:10]


def main() -> None:
    """Copy all the figures of FIGURES."""
    print("Copying figures.")
    for name, fig_dirs in (("PTtools", PTTOOLS_FIG_DIRS), ("PTPlot", PTPLOT_FIG_DIRS)):
        print(f"The {name} figures are from the nightly run of {run_date(fig_dirs[0])} ({fig_dirs[0]}).")
    for fig in FIGURES:
        match fig:
            case (src_dirs, name):
                copy_fig(src_dirs, name)
            case (src_dirs, name, target_name):
                copy_fig(src_dirs, name, target_name)
    print("Figures copied.")


if __name__ == "__main__":
    main()
