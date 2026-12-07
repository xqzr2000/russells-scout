"""Scout labels on a phone: the `scout label` queue as a marimo app (Phase 4, task 4.3).

One posting at a time, with Yes / Maybe / No buttons, an optional note, Skip and Undo. It
reads and writes the same `labels` table as `scout label`, through the same functions
(`scout.label.queue`, `record`, `undo`), so the two can be mixed freely. Every answer is
saved at once; closing the page loses nothing but this visit's skips.

On the box it runs in the `label-app` container, started and stopped by
`ops/label-app.sh` and reached from the home network only (docs/box-setup.md, "Labelling
on your phone"). Locally, with a test database:

    SCOUT_DB_HOST=... SCOUT_INGEST_PASSWORD=... marimo run notebooks/label_app.py
"""

import marimo

__generated_with = "0.26.1"
app = marimo.App(width="compact", app_title="Scout labels")


@app.cell
def _():
    import html

    import marimo as mo

    from scout import config, db, label

    return config, db, html, label, mo


@app.cell
def _(config, db):
    cfg = config.load()
    _box = {}

    def conn():
        """This visit's connection, reopened if the database dropped it."""
        c = _box.get("c")
        if c is None or c.closed or c.broken:
            c = db.connect("ingest", autocommit=True)
            _box["c"] = c
        return c

    def drop_conn():
        c = _box.pop("c", None)
        if c is not None:
            try:
                c.close()
            except Exception:
                pass

    return cfg, conn, drop_conn


@app.cell
def _(mo):
    # `tick` re-reads the queue and the counts after every answer, skip or undo. The rest is
    # plain Python state for this visit, so typing a note never rebuilds the buttons.
    get_tick, set_tick = mo.state(0)
    get_msg, set_msg = mo.state("")
    skipped = set()  # posting ids skipped this visit (offered again next visit)
    history = []  # (posting id, copy ids, answer, title), for Undo
    pin = {"id": None}  # an undone posting comes back first
    note_box = {"text": ""}
    return get_msg, get_tick, history, note_box, pin, set_msg, set_tick, skipped


@app.cell
def _(mo):
    group = mo.ui.dropdown(
        options={
            "Every group, in order": "all",
            "Strong": "strong",
            "Possible": "possible",
            "Explore": "explore",
            "Removed": "removed",
        },
        value="Every group, in order",
        label="Group",
        full_width=True,
    )
    mo.vstack([mo.md("## Scout labels"), group])
    return (group,)


@app.cell
def _(cfg, conn, drop_conn, get_tick, group, label, pin, skipped):
    get_tick()
    try:
        _rows = label.queue(conn(), cfg, None if group.value == "all" else group.value)
        load_error = None
    except Exception as _e:
        drop_conn()
        _rows, load_error = [], str(_e)
    todo = [r for r in _rows if r["id"] not in skipped]
    todo.sort(key=lambda r: r["id"] != pin["id"])  # stable: keeps the fixed order otherwise
    row = todo[0] if todo else None
    return load_error, row, todo


@app.cell
def _(html, label, load_error, mo, row, skipped, todo):
    def _card(r):
        e = html.escape
        place = " · ".join(e(str(x)) for x in (r["city"], r["area"], r["workplace"]) if x)
        found = e(", ".join(r["matched_terms"] or []) or "-")
        url = r["jump_url"] or ""
        link = (
            f' · <a href="{e(url, quote=True)}" target="_blank" rel="noopener noreferrer">'
            "job page ↗</a>"
            if url.startswith(("https://", "http://"))
            else ""
        )
        return mo.Html(
            f'<div style="font-size:0.85em;color:#666">{len(todo)} to do · '
            f"{e(label.GROUPS[r['grp']])} · #{r['id']}</div>"
            f'<div style="font-size:1.25em;font-weight:600;margin:0.3em 0">'
            f"{e(r['title'] or '(no title)')}</div>"
            f"<div><b>{e(r['employer'] or '(no employer)')}</b></div>"
            f"<div>{place}{link}</div>"
            f'<div style="font-size:0.85em;color:#666">found by {found} '
            f"({e(r['found_via'] or '-')}) · trust {r['trust_score'] or 0:+d}</div>"
        )

    if load_error:
        _out = mo.callout(mo.Html(f"Can't read the queue: {html.escape(load_error)}"), "danger")
    elif row is None:
        _left = f" ({len(skipped)} skipped this visit)" if skipped else ""
        _out = mo.callout(mo.md(f"**Nothing left to label in this group.**{_left}"), "success")
    else:
        _out = _card(row)
    _out
    return


@app.cell
def _(mo, note_box, row):
    note_box["text"] = ""  # a new posting starts with an empty note

    def _keep(value):
        note_box["text"] = value

    note = mo.ui.text(
        placeholder="Note (optional): why no or maybe",
        max_length=500,
        full_width=True,
        on_change=_keep,
    )
    note if row is not None else None
    return (note,)


@app.cell
def _(
    conn,
    drop_conn,
    history,
    label,
    mo,
    note_box,
    pin,
    row,
    set_msg,
    set_tick,
    skipped,
):
    def _bump():
        set_tick(lambda t: t + 1)

    def _answer(ans):
        def go(_value):
            if row is None:
                return
            try:
                copies = label.record(conn(), row, ans, note_box["text"])
            except Exception as e:
                drop_conn()
                set_msg(f"⚠️ Not saved, try again: {e}")
                return
            history.append((row["id"], copies, ans, row["title"]))
            pin["id"] = None
            extra = f" (and {len(copies)} copy of the same job)" if copies else ""
            set_msg(f"Saved {ans}: {row['title']}{extra}")
            _bump()

        return go

    def _skip(_value):
        if row is None:
            return
        skipped.add(row["id"])
        pin["id"] = None
        set_msg(f"Skipped: {row['title']} (offered again next visit)")
        _bump()

    def _undo(_value):
        if not history:
            set_msg("Nothing to undo.")
            return
        pid, copies, ans, title = history.pop()
        try:
            label.undo(conn(), [pid, *copies])
        except Exception as e:
            history.append((pid, copies, ans, title))
            drop_conn()
            set_msg(f"⚠️ Not undone, try again: {e}")
            return
        skipped.discard(pid)
        pin["id"] = pid
        set_msg(f"Undone: {title} (was {ans})")
        _bump()

    def _unskip(_value):
        skipped.clear()
        set_msg("Skipped postings are back.")
        _bump()

    _off = row is None
    yes_button = mo.ui.button(
        label="Yes", kind="success", full_width=True, disabled=_off, on_change=_answer("yes")
    )
    maybe_button = mo.ui.button(
        label="Maybe", kind="warn", full_width=True, disabled=_off, on_change=_answer("maybe")
    )
    no_button = mo.ui.button(
        label="No", kind="danger", full_width=True, disabled=_off, on_change=_answer("no")
    )
    skip_button = mo.ui.button(label="Skip", full_width=True, disabled=_off, on_change=_skip)
    undo_button = mo.ui.button(label="Undo", full_width=True, disabled=not history, on_change=_undo)
    unskip_button = mo.ui.button(
        label=f"Bring back {len(skipped)} skipped", full_width=True, on_change=_unskip
    )
    _rows = [
        mo.hstack([yes_button, maybe_button, no_button], widths="equal", gap=0.5),
        mo.hstack([skip_button, undo_button], widths="equal", gap=0.5),
    ]
    if skipped:
        _rows.append(unskip_button)
    mo.vstack(_rows, gap=0.5)
    return maybe_button, no_button, skip_button, undo_button, unskip_button, yes_button


@app.cell
def _(get_msg, html, mo):
    _m = get_msg()
    mo.Html(f'<div style="font-size:0.9em;color:#444">{html.escape(_m)}</div>') if _m else None
    return


@app.cell
def _(html, mo, row):
    _desc = (row or {}).get("description") or ""
    _short = " ".join(_desc.split())
    if row is None:
        _out = None
    elif not _desc:
        _out = mo.Html('<p style="color:#888"><i>No description saved; open the job page.</i></p>')
    elif len(_short) <= 300:
        _out = mo.Html(f'<p style="color:#444">{html.escape(_short)}</p>')
    else:
        _out = mo.vstack(
            [
                mo.Html(f'<p style="color:#444">{html.escape(_short[:300])}…</p>'),
                mo.accordion(
                    {
                        "Full description": mo.Html(
                            f'<div style="white-space:pre-line">{html.escape(_desc)}</div>'
                        )
                    }
                ),
            ]
        )
    _out
    return


@app.cell
def _(cfg, conn, drop_conn, get_tick, html, label, mo):
    get_tick()
    try:
        _t = label.stats(conn(), cfg, out=lambda _line: None)
    except Exception as _e:
        drop_conn()
        _t = None
    if _t is None:
        _out = None
    else:
        _cells = ""
        _done = 0
        for _name in label.GROUPS.values():
            _c = _t.get(_name, {})
            _cells += (
                f'<tr><td style="text-align:left">{html.escape(_name)}</td>'
                f"<td>{_c.get('yes', 0)}</td>"
                f"<td>{_c.get('maybe', 0)}</td><td>{_c.get('no', 0)}</td>"
                f"<td><b>{_c.get('unlabelled', 0)}</b></td></tr>"
            )
            _done += _c.get("yes", 0) + _c.get("maybe", 0) + _c.get("no", 0)
        _ex = _t.get("explore", {})
        _ex_done = _ex.get("yes", 0) + _ex.get("maybe", 0) + _ex.get("no", 0)
        _out = mo.Html(
            '<table style="font-size:0.85em;width:100%;text-align:right">'
            '<tr><th style="text-align:left">group</th><th>yes</th><th>maybe</th><th>no</th>'
            f"<th>to do</th></tr>{_cells}</table>"
            f'<div style="font-size:0.85em;margin-top:0.4em">Labelled {_done} of 150 · '
            f"explore {_ex_done} of 30</div>"
        )
    _out
    return


if __name__ == "__main__":
    app.run()
