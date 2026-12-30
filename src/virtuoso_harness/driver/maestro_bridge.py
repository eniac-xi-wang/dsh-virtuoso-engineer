"""ADE Maestro / Assembler bridge wrapping virtuoso_bridge.virtuoso.maestro with Scratch guards
and Live Stage Review Card output.
"""

import json
from pathlib import Path

from ..core.protocol import HarnessError
from .bridge_adapter import _literal


def _to_jsonable(obj):
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, (list, tuple)):
        return [_to_jsonable(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): _to_jsonable(v) for k, v in obj.items()}
    if hasattr(obj, "model_dump"):
        return _to_jsonable(obj.model_dump())
    if hasattr(obj, "__dict__"):
        return _to_jsonable({k: v for k, v in vars(obj).items() if not k.startswith("_")})
    return str(obj)


def _read_maestro_setup(bridge, session: str) -> dict:
    """Query tests, design variables, corners, and run mode directly from an open Maestro session."""
    s_lit = _literal(session)
    expr = (
        f"let((sdb tests vars corners runMode) "
        f"sdb = axlGetMainSetupDB({s_lit}) "
        f"when(sdb "
        f"  tests = foreach(mapcar tn cadr(axlGetTests(sdb)) "
        f"    let((tObj en) tObj = axlGetTest(sdb tn) en = car(errset(axlGetEnabled(tObj) nil)) list(tn if(en t nil)))) "
        f"  vars = foreach(mapcar vn cadr(axlGetVars(sdb)) "
        f"    let((vObj val) vObj = axlGetVar(sdb vn) val = car(errset(axlGetVarValue(vObj) nil)) list(vn or(val \"\")))) "
        f"  corners = foreach(mapcar cn cadr(axlGetCorners(sdb)) "
        f"    let((cObj en) cObj = axlGetCorner(sdb cn) en = car(errset(axlGetEnabled(cObj) nil)) list(cn if(en t nil)))) "
        f"  runMode = car(errset(axlGetCurrentRunMode({s_lit}) nil)) "
        f"  list(or(runMode \"\") tests vars corners)))"
    )
    raw = bridge.execute(expr)
    if not isinstance(raw, list) or len(raw) < 4:
        return {"run_mode": "", "tests": [], "vars": {}, "corners": []}
    run_mode, raw_tests, raw_vars, raw_corners = raw[0], raw[1] or [], raw[2] or [], raw[3] or []
    return {
        "run_mode": str(run_mode or ""),
        "tests": [{"name": str(t[0]), "enabled": bool(t[1])} for t in raw_tests if isinstance(t, list) and len(t) >= 2],
        "vars": {str(v[0]): str(v[1]) for v in raw_vars if isinstance(v, list) and len(v) >= 2},
        "corners": [
            {"name": str(c[0]), "enabled": bool(c[1])} for c in raw_corners if isinstance(c, list) and len(c) >= 2
        ],
    }


def _build_maestro_card(
    lib: str,
    cell: str,
    view: str,
    *,
    action: str,
    history: str | None = None,
    snapshot: dict | None = None,
    results: dict | None = None,
    title: str | None = None,
) -> dict:
    """Build a structured Live Stage Review Card from Maestro setup snapshot or history results."""
    specs = []
    tables = []
    notes = []
    overall = "info"

    if results and isinstance(results, dict):
        points = results.get("points") or []
        pass_cnt = 0
        fail_cnt = 0
        rows = []
        for pt in points[:60]:
            corner = pt.get("corner") or pt.get("point") or "nominal"
            outputs = pt.get("outputs") or {}
            if isinstance(outputs, dict):
                for oname, oval in sorted(outputs.items()):
                    if isinstance(oval, dict):
                        val_txt = str(oval.get("value", oval.get("val", "—")))
                        st_raw = str(oval.get("pass_fail", oval.get("status", "info"))).lower()
                        spec_txt = str(oval.get("spec", "—"))
                    else:
                        val_txt = str(oval)
                        st_raw = "info"
                        spec_txt = "—"
                    st = "pass" if st_raw in ("pass", "true", "ok") else ("fail" if st_raw in ("fail", "false") else "info")
                    if st == "pass":
                        pass_cnt += 1
                    elif st == "fail":
                        fail_cnt += 1
                    rows.append({"cells": [str(corner), str(oname), val_txt, spec_txt, st.upper()], "status": st})
        if fail_cnt > 0:
            overall = "fail"
        elif pass_cnt > 0:
            overall = "pass"
        specs.append(
            {
                "name": "Maestro History",
                "target": f"{len(points)} point(s)",
                "measured": history or "latest",
                "margin": f"{pass_cnt} pass / {fail_cnt} fail" if (pass_cnt or fail_cnt) else f"{len(rows)} outputs",
                "status": overall,
            }
        )
        if rows:
            tables.append(
                {
                    "title": f"Maestro Scalar Outputs ({history or 'latest'})",
                    "columns": ["Corner / Point", "Output", "Measured", "Spec", "Status"],
                    "rows": rows[:80],
                }
            )

    if snapshot and isinstance(snapshot, dict):
        tests = snapshot.get("tests") or []
        corners = snapshot.get("corners") or []
        variables = snapshot.get("vars") or snapshot.get("variables") or {}
        specs.append(
            {
                "name": "Tests / Corners",
                "target": f"{lib}/{cell}/{view}",
                "measured": f"{len(tests)} test(s) · {len(corners)} corner(s)",
                "margin": f"{len(variables)} var(s)" if isinstance(variables, (dict, list)) else "",
                "status": "info",
            }
        )
        if isinstance(variables, dict) and variables:
            tables.append(
                {
                    "title": "Design Variables",
                    "columns": ["Variable", "Value"],
                    "rows": [{"cells": [str(k), str(v)], "status": "info"} for k, v in sorted(variables.items())[:50]],
                }
            )
        if isinstance(corners, list) and corners:
            c_rows = []
            for c in corners[:40]:
                if isinstance(c, dict):
                    cname = str(c.get("name") or "")
                    en = bool(c.get("enabled", True))
                    c_rows.append(
                        {"cells": [cname, "ENABLED" if en else "DISABLED"], "status": "pass" if en else "info"}
                    )
                else:
                    c_rows.append({"cells": [str(c), "ENABLED"], "status": "info"})
            tables.append({"title": "Configured Corners", "columns": ["Corner", "State"], "rows": c_rows})

    return {
        "title": title or f"ADE Maestro ({action}) — {cell}",
        "subtitle": f"{lib}/{cell}/{view}" + (f" · {history}" if history else ""),
        "status": overall,
        "summary": f"Maestro {action} on {lib}/{cell}/{view}" + (f" (history={history})" if history else ""),
        "specs": specs,
        "tables": tables,
        "notes": notes,
        "focus_lib": lib,
        "focus_cell": cell,
        "focus_view": view,
    }


def run_maestro(
    bridge,
    *,
    lib: str,
    cell: str,
    view: str = "maestro",
    action: str = "inspect",
    active_scratch: str | None = None,
    display_mode: str = "headless",
    var_specs: list[str] | None = None,
    corner_specs: list[str] | None = None,
    history: str | None = None,
    timeout: float = 600.0,
    out_card: Path | None = None,
) -> dict:
    """Inspect, modify (Scratch-guarded), run, or read results from an ADE Maestro view."""
    act = (action or "inspect").lower()
    if act not in ("inspect", "set-var", "set-corner", "run", "results"):
        raise HarnessError(
            "E_SIM",
            f"Unsupported Maestro action: {action!r} (expected inspect, set-var, set-corner, run, or results)",
        )
    if act in ("set-var", "set-corner"):
        if not active_scratch or lib != active_scratch:
            raise HarnessError(
                "E_SANDBOX",
                f"Maestro write action '{act}' is restricted to the active Scratch library "
                f"({active_scratch or 'none'}). Fork first with `vh ws fork`.",
            )

    client = bridge.client
    maestro = client.maestro
    from virtuoso_bridge.virtuoso.maestro.reader import NoResults

    use_gui = act == "run" and display_mode == "gui"
    session = None
    opened_by_us = False
    try:
        if use_gui:
            session = maestro.open_gui_session(lib, cell, view=view)
            opened_by_us = True
        else:
            mode = "r" if act in ("inspect", "results") else "a"
            session = maestro.open_session(lib, cell, mode=mode, view=view)
            opened_by_us = True
        if not session:
            raise HarnessError("E_SKILL", f"Failed to open Maestro session for {lib}/{cell}/{view}")

        if act == "inspect":
            snap = _read_maestro_setup(bridge, session)
            histories = []
            try:
                histories = _to_jsonable(maestro.list_histories(session) or [])
            except Exception:
                pass
            mc_cfg = None
            try:
                mc_cfg = _to_jsonable(maestro.get_monte_carlo_config(session))
            except Exception:
                pass
            res = {
                "action": "inspect",
                "lib": lib,
                "cell": cell,
                "view": view,
                "snapshot": snap,
                "histories": histories,
                "monte_carlo": mc_cfg,
            }
            card = _build_maestro_card(lib, cell, view, action="inspect", snapshot=snap)
            res["card"] = card
            if out_card is not None:
                out_card.parent.mkdir(parents=True, exist_ok=True)
                out_card.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
                res["card_path"] = str(out_card)
            return res

        if act == "set-var":
            if not var_specs:
                raise HarnessError("E_SIM", "set-var requires at least one --var NAME=VALUE")
            updated = {}
            for raw in var_specs:
                k, sep, v = str(raw).partition("=")
                if not sep or not k.strip():
                    raise HarnessError("E_SIM", f"Invalid --var spec (expected NAME=VALUE): {raw}")
                maestro.set_var(k.strip(), v.strip(), session=session)
                updated[k.strip()] = v.strip()
            maestro.save_setup(lib, cell, session=session, view=view)
            snap = _read_maestro_setup(bridge, session)
            return {"action": "set-var", "lib": lib, "cell": cell, "view": view, "updated": updated, "snapshot": snap}

        if act == "set-corner":
            if not corner_specs:
                raise HarnessError("E_SIM", "set-corner requires at least one --corner NAME=on|off")
            updated = {}
            for raw in corner_specs:
                k, sep, v = str(raw).partition("=")
                if not sep or not k.strip():
                    raise HarnessError("E_SIM", f"Invalid --corner spec (expected NAME=on|off): {raw}")
                en = v.strip().lower() in ("on", "true", "1", "yes", "enable", "enabled")
                maestro.set_corner(k.strip(), enabled=en, session=session)
                updated[k.strip()] = en
            maestro.save_setup(lib, cell, session=session, view=view)
            snap = _read_maestro_setup(bridge, session)
            return {"action": "set-corner", "lib": lib, "cell": cell, "view": view, "updated": updated, "snapshot": snap}

        if act == "results":
            target_hist = history
            if not target_hist:
                hists = maestro.list_histories(session) or []
                if not hists:
                    raise HarnessError("E_SIM", f"No Maestro simulation histories found in {lib}/{cell}/{view}")
                last = hists[-1]
                target_hist = last.get("name") if isinstance(last, dict) else str(last)
            data = maestro.read_results(session, history=target_hist, compact=True)
            if isinstance(data, NoResults):
                raise HarnessError("E_SIM", data.reason or f"No Maestro results for history {target_hist}")
            card = _build_maestro_card(lib, cell, view, action="results", history=target_hist, results=data)
            res = {"action": "results", "lib": lib, "cell": cell, "view": view, "history": target_hist, "results": data, "card": card}
            if out_card is not None:
                out_card.parent.mkdir(parents=True, exist_ok=True)
                out_card.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
                res["card_path"] = str(out_card)
            return res

        # act == "run"
        hist, status = maestro.run_and_wait(session=session, timeout=int(max(30, timeout)))
        if status != "done" or not hist or hist == "nil":
            raise HarnessError("E_SIM", f"Maestro run did not complete cleanly (status={status}, history={hist})")
        data = maestro.read_results(session, history=hist, compact=True)
        parsed = None if isinstance(data, NoResults) else data
        card = _build_maestro_card(lib, cell, view, action="run", history=hist, results=parsed)
        res = {
            "action": "run",
            "lib": lib,
            "cell": cell,
            "view": view,
            "history": hist,
            "status": status,
            "results": parsed,
            "card": card,
        }
        if out_card is not None:
            out_card.parent.mkdir(parents=True, exist_ok=True)
            out_card.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
            res["card_path"] = str(out_card)
        return res
    except HarnessError:
        raise
    except Exception as exc:
        raise HarnessError("E_SIM", f"Maestro {act} failed for {lib}/{cell}/{view}: {exc}") from exc
    finally:
        if session and opened_by_us:
            try:
                if use_gui:
                    maestro.close_gui_session(session)
                else:
                    maestro.close_session(session)
            except Exception:
                pass
