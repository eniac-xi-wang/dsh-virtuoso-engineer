"""Launch a site-installed engine in its own run directory without a CIW bridge."""

import os
import re
import subprocess

_LICENSE = re.compile(
    r"licen[cs](?:e|ing).{0,100}(?:fail|error|denied|invalid|expired|unavailable|not available|timeout)"
    r"|(?:fail|error|denied|unable|cannot|can't|invalid|expired).{0,100}licen[cs]e"
    r"|no such feature|checkout failed|failed to check ?out|(?:flexlm|flexnet|lmgrd).{0,60}(?:fail|error)",
    re.I,
)
_FATAL = re.compile(
    r"^\s*(?:\*Error\*|(?:ERROR|FATAL)\s*(?:\([\w-]+\)\s*)?:|(?:Fatal )?Error found by spectre\b)",
    re.I,
)
_HEADING = re.compile(r"^(?:fatal )?error found by spectre\b", re.I)


def diagnostics(log):
    """Keep the first specific diagnostic, including indented file/line continuations."""
    error = detail = fallback = None
    indent = None
    with log.open(errors="replace") as lines:
        for line in lines:
            text = line.strip()
            depth = len(line) - len(line.lstrip())
            if _LICENSE.search(line):
                error = "Simulation license checkout failed"
                fallback = fallback or text
            if _FATAL.match(text):
                error = error or "Simulation engine reported an error"
                indent = None
                if _HEADING.match(text):
                    fallback = fallback or text
                elif not detail:
                    detail, indent = text[:512], depth
            elif indent is not None and text and depth > indent and len(detail) < 512:
                detail = (detail + " " + text)[:512]
            else:
                indent = None
    return error, detail or (fallback and fallback[:512])


def command(source, directory, args, *, engine="auto"):
    selected = (engine or "auto").lower()
    suffix = source.suffix.lower()
    if selected == "auto":
        if suffix in {".ocn", ".ocean", ".il"}:
            selected = "ocean"
        elif suffix in {".drc", ".calibre", ".rs"}:
            selected = "drc"
        elif suffix == ".lvs":
            selected = "lvs"
        elif suffix in {".pex", ".xrc"}:
            selected = "pex"
        else:
            selected = "spectre"

    if selected in {"drc", "lvs", "pex"}:
        from . import verify_runner

        return selected, verify_runner.build_command(selected, source, directory, tuple(args))

    if any(
        arg.split("=", 1)[0] in {"-format", "-raw", "+log", "-restore", "-replay"} for arg in args
    ):
        raise ValueError("Output format, results directory and script are managed by vh")
    if selected == "ocean":
        return "ocean", [os.getenv("VH_OCEAN", "ocean"), "-nograph", "-restore", str(source), *args]
    if selected != "spectre":
        raise ValueError(f"Unsupported engine: {selected}")
    from virtuoso_bridge.spectre.runner import _build_spectre_argv

    return "spectre", _build_spectre_argv(
        spectre_cmd=os.getenv("VH_SPECTRE", "spectre"),
        spectre_args=args,
        netlist_path=str(source),
        raw_dir=str(directory / "raw"),
        output_format="psfbin",
    )


def execute(directory, command, slot, engine):
    log = directory / "run.log"
    with log.open("ab") as out:
        proc = subprocess.run(
            command,
            cwd=directory,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            pass_fds=(slot,),
            env=dict(os.environ, VH_JOB_DIR=str(directory), VH_RAW_DIR=str(directory / "raw")),
        )
    if proc.returncode == 0 and engine in {"spectre", "drc", "lvs", "pex"}:
        return 0, None, None
    error, diagnostic = diagnostics(log)
    if proc.returncode and not error:
        error = f"Engine exited with status {proc.returncode}"
    return proc.returncode, error, diagnostic
