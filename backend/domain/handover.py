"""Shift handover kits: eight reference samples per leaf-growth form.

Rules implemented here:

* Each handover carries exactly ``KIT_SIZE`` (eight) samples for every form.
* Sealed library samples are forced into the kit ("已封样的照带"); the remaining
  slots are filled from same-form library samples ("空位从同类补").
* Distances are raw Euclidean distances over the three readings
  (leaflet_ratio, thickness, edge_variation) -- no standardization here.
* Every in-library sample is scored by its distance to the nearest selected
  sample of the same form; the handover report carries the per-sample values,
  the whole-library average and the farthest distance.
* Withdrawals are applied first in the same transaction as the handover, so a
  withdrawn ref can never be selected.
* Withdrawing a member of the current active kit pauses order intake until a
  new complete handover is committed. Accepted classifications stay pinned to
  the kit they were accepted against.
"""
from __future__ import annotations

from hashlib import sha256
import itertools
import json
import math
import re
import uuid

from core.errors import DomainError
from domain.origins import CODE
from domain.shape_readings import METRICS, CORE_COLUMNS

FORMS = ("fern", "succulent", "trailing")
KIT_SIZE = 8
ADVISORY_KEY = 884302
CODE_RE = re.compile(CODE)

# Request keys accepted for the withdrawal / selection parts of the handover
# payload.  The canonical schema uses ``withdraw`` and ``picks``; the aliases
# keep the interface tolerant of the wording used by callers.
WITHDRAW_KEYS = ("withdraw", "withdrawals", "withdrawn", "withdraw_refs", "withdraw_samples",
                 "withdrawn_refs", "withdraw_sample_refs", "removed", "remove", "retire", "retired")
SEAL_KEYS = ("seal", "sealed", "sealed_refs", "seal_refs")
PICKS_KEYS = ("picks", "selections", "selection", "chosen", "selected", "kit", "kits", "sets",
              "samples", "sample_list", "refs", "items", "handover_samples")


# --------------------------------------------------------------------------- #
# Pure geometry and selection
# --------------------------------------------------------------------------- #

def euclidean(a, b) -> float:
    return math.sqrt(sum((a[i] - b[i]) ** 2 for i in range(len(METRICS))))


def row_vector(row) -> tuple[float, float, float]:
    return tuple(float(row[name]) for name in METRICS)


def distance_matrix(vectors: list[tuple[float, float, float]]) -> list[list[float]]:
    n = len(vectors)
    matrix = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            d = euclidean(vectors[i], vectors[j])
            matrix[i][j] = d
            matrix[j][i] = d
    return matrix


def nearest_scores(matrix, universe, kit) -> tuple[dict[int, float], float, float]:
    """Return per-universe-index nearest distance, mean and max for a kit."""
    per: dict[int, float] = {}
    total = 0.0
    farthest = 0.0
    for i in universe:
        row = matrix[i]
        d = row[kit[0]]
        for j in kit[1:]:
            candidate = row[j]
            if candidate < d:
                d = candidate
        per[i] = d
        total += d
        if d > farthest:
            farthest = d
    return per, total / len(universe), farthest


def _best_exact(rows, forced_indices, optional_indices, need):
    """Enumerate every ``need``-subset of optional rows.

    The deterministic objective is the lexicographic pair
    ``(whole-form mean nearest distance, max nearest distance)``; enumeration
    order follows ref order so exact ties resolve to the first combination.
    """
    vectors = [row_vector(r) for r in rows]
    matrix = distance_matrix(vectors)
    universe = list(range(len(rows)))
    forced = tuple(forced_indices)
    best_key = None
    best_kit = None
    for combo in itertools.combinations(optional_indices, need):
        kit = forced + combo
        _per, mean, farthest = nearest_scores(matrix, universe, kit)
        key = (mean, farthest)
        if best_key is None or key < best_key:
            best_key = key
            best_kit = kit
    return best_kit, best_key, matrix


def _greedy_and_swap(rows, forced_indices, optional_indices, need):
    """Deterministic forward greedy followed by swap local search."""
    vectors = [row_vector(r) for r in rows]
    matrix = distance_matrix(vectors)
    universe = list(range(len(rows)))
    kit = list(forced_indices)
    pool = list(optional_indices)

    def score(k):
        _per, mean, farthest = nearest_scores(matrix, universe, tuple(k))
        return mean, farthest

    while len(kit) < KIT_SIZE:
        best_idx = None
        best_key = None
        for idx in pool:  # pool is ref-sorted, giving deterministic tie-break
            key = score(kit + [idx])
            if best_key is None or key < best_key:
                best_key = key
                best_idx = idx
        kit.append(best_idx)
        pool.remove(best_idx)

    improved = True
    while improved:
        improved = False
        current_key = score(kit)
        for pos, chosen in enumerate(kit):
            if chosen in forced_indices:
                continue
            for candidate in pool:
                trial = kit[:pos] + [candidate] + kit[pos + 1:]
                key = score(trial)
                if key < current_key:
                    kit = trial
                    pool.remove(candidate)
                    pool.append(chosen)
                    current_key = key
                    improved = True
                    break
            if improved:
                break
    return tuple(kit), score(kit), matrix


def optimize_form(form_rows: list[dict]) -> list[str]:
    """Return eight ref ids for one form, honouring sealed forced samples."""
    rows = sorted(form_rows, key=lambda r: r["ref"])
    forced = [i for i, r in enumerate(rows) if r["sealed"]]
    forced_set = set(forced)
    optional = [i for i in range(len(rows)) if i not in forced_set]
    need = KIT_SIZE - len(forced)
    if need < 0:
        raise DomainError(409, f"More than {KIT_SIZE} sealed samples for one leaf form; cannot carry all")
    if len(rows) < KIT_SIZE:
        raise DomainError(409, f"Each leaf form needs at least {KIT_SIZE} in-library samples")
    if len(optional) < need:
        raise DomainError(409, "Not enough same-form samples to fill the handover slots")

    combos = math.comb(len(optional), need) if need else 1
    if combos <= 300_000:
        kit, _key, _matrix = _best_exact(rows, forced, optional, need)
    else:
        kit, _key, _matrix = _greedy_and_swap(rows, forced, optional, need)
    chosen = [rows[i]["ref"] for i in kit]
    # Stable slot order: sealed first (ref order), then the rest by ref.
    sealed_refs = sorted(r["ref"] for r in rows if r["sealed"])
    extra_refs = sorted(ref for ref in chosen if ref not in set(sealed_refs))
    return sealed_refs + extra_refs


def score_selection(form_rows: list[dict], chosen_refs: list[str]):
    """Score an explicit selection against every in-library form sample."""
    rows = sorted(form_rows, key=lambda r: r["ref"])
    by_ref = {r["ref"]: r for r in rows}
    missing = [ref for ref in chosen_refs if ref not in by_ref]
    if missing:
        raise DomainError(409, f"Selected samples are not in the same-form library: {', '.join(missing)}")
    vectors = [row_vector(r) for r in rows]
    matrix = distance_matrix(vectors)
    index = {r["ref"]: i for i, r in enumerate(rows)}
    kit = tuple(index[ref] for ref in chosen_refs)
    per_idx, mean, farthest = nearest_scores(matrix, list(range(len(rows))), kit)
    per_ref = {rows[i]["ref"]: per_idx[i] for i in per_idx}
    return per_ref, mean, farthest


def kit_hash(rows: list[dict]) -> str:
    """Training-set SHA-256 using the same canonical projection and ref order
    as the QDA assessment path (``kit_samples`` returns rows ORDER BY ref)."""
    projected = [
        {name: row[name] for name in ("ref", "growth_form", *METRICS)}
        for row in sorted(rows, key=lambda r: r["ref"])
    ]
    return sha256(json.dumps(projected, sort_keys=True).encode()).hexdigest()


# --------------------------------------------------------------------------- #
# Payload normalization
# --------------------------------------------------------------------------- #

def _as_ref_list(value, field: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise DomainError(422, f"{field} must be a list of sample numbers")
    refs: list[str] = []
    for item in value:
        if isinstance(item, str):
            ref = item.strip()
        elif isinstance(item, dict) and isinstance(item.get("ref"), str):
            ref = item["ref"].strip()
        else:
            raise DomainError(422, f"{field} contains an invalid sample number")
        if not CODE_RE.fullmatch(ref):
            raise DomainError(422, f"Invalid sample number: {ref!r}")
        refs.append(ref)
    if len(set(refs)) != len(refs):
        raise DomainError(422, f"{field} contains duplicate sample numbers")
    return refs


def _normalize_picks(value) -> dict[str, list[str]] | None:
    if value is None:
        return None
    result: dict[str, list[str]] = {}
    if isinstance(value, dict):
        # Canonical mapping: {fern: [refs], ...}.
        for key, val in value.items():
            form = str(key).strip().lower()
            if form in FORMS:
                result[form] = _as_ref_list(val, f"picks.{form}")
            elif isinstance(val, (str, list)):
                # Possibly a flat mapping of ref -> anything; ignore unknown
                # keys only when they are not form groups.
                raise DomainError(422, f"Unknown leaf form in picks: {key!r}")
        if not result:
            raise DomainError(422, "picks must map each leaf form to eight sample numbers")
        return result
    if isinstance(value, list):
        # Flat list of refs (strings) or {growth_form, ref} objects.
        flat: list[str] = []
        grouped: dict[str, list[str]] = {}
        for item in value:
            if isinstance(item, str):
                flat.append(item)
            elif isinstance(item, dict):
                ref = item.get("ref") or item.get("sample") or item.get("sample_ref")
                form = item.get("growth_form") or item.get("form")
                if not isinstance(ref, str):
                    raise DomainError(422, "picks items must contain a sample ref")
                if form in FORMS:
                    grouped.setdefault(form, []).append(ref)
                else:
                    flat.append(ref)
            else:
                raise DomainError(422, "picks must be a mapping or a list of sample numbers")
        if flat:
            return {"__flat__": _as_ref_list(flat, "picks")}
        if grouped:
            return {f: _as_ref_list(refs, f"picks.{f}") for f, refs in grouped.items()}
    raise DomainError(422, "picks must be a mapping of leaf form to sample numbers")


def normalize_payload(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise DomainError(422, "Request body must be a JSON object")
    code = payload.get("code") or payload.get("handover_code") or payload.get("batch")
    if code is not None:
        code = str(code).strip()
        if not CODE_RE.fullmatch(code):
            raise DomainError(422, f"Invalid handover code: {code!r}")
    note = payload.get("note") or payload.get("remark") or payload.get("comment")
    if note is not None:
        note = str(note)[:200]

    withdraw_refs = []
    for key in WITHDRAW_KEYS:
        if key in payload and payload[key] is not None:
            withdraw_refs = _as_ref_list(payload[key], key)
            break

    seal_refs = []
    for key in SEAL_KEYS:
        if key in payload and payload[key] is not None:
            seal_refs = _as_ref_list(payload[key], key)
            break

    picks = None
    for key in PICKS_KEYS:
        if key in payload and payload[key] is not None:
            picks = _normalize_picks(payload[key])
            break

    reason = payload.get("reason")
    if reason is not None:
        reason = str(reason)[:200]
    return {
        "code": code, "note": note, "reason": reason,
        "withdraw": withdraw_refs, "seal": seal_refs, "picks": picks,
    }


# --------------------------------------------------------------------------- #
# Persistence and state
# --------------------------------------------------------------------------- #

def lock_shift(conn):
    """Serialize handover / withdrawal / intake-acceptance decisions."""
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (ADVISORY_KEY,))


def current_set(conn):
    return conn.execute(
        "SELECT * FROM handover_sets WHERE status='active' ORDER BY id DESC LIMIT 1"
    ).fetchone()


def intake_state(conn) -> dict:
    """Derived intake state: paused iff the active kit lost a member."""
    current = current_set(conn)
    if current is None:
        return {"status": "unconfigured", "intake_open": True, "active": None, "paused_refs": []}
    paused = [row["ref"] for row in conn.execute(
        """
        SELECT i.ref FROM handover_set_items i
        JOIN reference_shapes r ON r.ref = i.ref
        WHERE i.set_id = %s AND r.withdrawn_at IS NOT NULL
        ORDER BY i.growth_form, i.slot
        """,
        (current["id"],),
    ).fetchall()]
    status = "paused" if paused else "open"
    return {
        "status": status,
        "intake_open": status == "open",
        "active": current,
        "paused_refs": paused,
    }


def guard_intake(conn):
    """Called when a shape judgment is accepted. Returns the pinned set row."""
    lock_shift(conn)
    state = intake_state(conn)
    if state["status"] == "paused":
        refs = ", ".join(state["paused_refs"])
        raise DomainError(
            409,
            f"Reference kit is paused because active sample(s) {refs} were withdrawn; "
            "assemble a new complete handover set before accepting shape judgments",
        )
    return state["active"]


def kit_samples(conn, code: str):
    """The immutable five-column rows of a handover kit, ordered by ref."""
    rows = conn.execute(
        """
        SELECT r.ref, r.growth_form, r.leaflet_ratio, r.thickness, r.edge_variation
        FROM handover_set_items i
        JOIN handover_sets h ON h.id = i.set_id
        JOIN reference_shapes r ON r.ref = i.ref
        WHERE h.code = %s
        ORDER BY r.ref
        """,
        (code,),
    ).fetchall()
    if not rows:
        raise DomainError(404, f"Handover set {code} not found")
    return rows


def seal_samples(conn, refs: list[str], actor: str):
    for ref in refs:
        row = shape_get(conn, ref, lock=True)
        if row["withdrawn_at"] is not None:
            raise DomainError(409, f"Withdrawn sample {ref} cannot be sealed")
        conn.execute("UPDATE reference_shapes SET sealed=true WHERE ref=%s", (ref,))


def set_sealed(conn, ref: str, sealed: bool, actor: str):
    lock_shift(conn)
    row = shape_get(conn, ref, lock=True)
    if sealed and row["withdrawn_at"] is not None:
        raise DomainError(409, f"Withdrawn sample {ref} cannot be sealed")
    conn.execute("UPDATE reference_shapes SET sealed=%s WHERE ref=%s", (sealed, ref))
    return shape_get(conn, ref)


def withdraw_one(conn, ref: str, actor: str, reason: str | None = None):
    lock_shift(conn)
    row = shape_get(conn, ref, lock=True)
    if row["withdrawn_at"] is not None:
        raise DomainError(409, f"Reference sample {ref} is already withdrawn")
    batch = f"WD-{uuid.uuid4().hex[:12].upper()}"
    conn.execute(
        "UPDATE reference_shapes SET withdrawn_at=now(), withdrawn_by=%s WHERE ref=%s",
        (actor, ref),
    )
    conn.execute(
        "INSERT INTO sample_withdrawals(ref,batch,actor,reason) VALUES(%s,%s,%s,%s)",
        (ref, batch, actor, reason),
    )
    state = intake_state(conn)
    return {
        "ref": ref, "withdrawn": True, "batch": batch, "actor": actor,
        "reason": reason, "withdrawn_at": conn.execute("SELECT now() AS ts").fetchone()["ts"],
        "intake_status": state["status"], "intake_open": state["intake_open"],
        "paused_refs": state["paused_refs"],
        "active_handover": state["active"]["code"] if state["active"] else None,
    }


def shape_get(conn, ref: str, *, lock=False):
    from domain.shape_readings import get as _get
    return _get(conn, ref, lock=lock)


def _available_rows(conn):
    return conn.execute(
        f"SELECT {CORE_COLUMNS}, sealed, withdrawn_at, withdrawn_by "
        "FROM reference_shapes WHERE withdrawn_at IS NULL ORDER BY ref"
    ).fetchall()


def submit(conn, payload: dict, actor: str) -> dict:
    data = normalize_payload(payload)
    lock_shift(conn)

    code = data["code"] or f"HO-{uuid.uuid4().hex[:12].upper()}"
    if conn.execute("SELECT 1 FROM handover_sets WHERE code=%s", (code,)).fetchone():
        raise DomainError(409, f"Handover code {code} already exists")

    # 1) Withdrawals land first; withdrawn refs are invisible to selection.
    withdrawn: list[str] = []
    for ref in data["withdraw"]:
        row = shape_get(conn, ref, lock=True)
        if row["withdrawn_at"] is not None:
            raise DomainError(409, f"Reference sample {ref} is already withdrawn")
        conn.execute(
            "UPDATE reference_shapes SET withdrawn_at=now(), withdrawn_by=%s WHERE ref=%s",
            (actor, ref),
        )
        conn.execute(
            "INSERT INTO sample_withdrawals(ref,batch,actor,reason) VALUES(%s,%s,%s,%s)",
            (ref, code, actor, data["reason"]),
        )
        withdrawn.append(ref)

    # 2) Optional inline sealing, then load the live library.
    if data["seal"]:
        seal_samples(conn, data["seal"], actor)

    rows = _available_rows(conn)
    by_form = {form: [r for r in rows if r["growth_form"] == form] for form in FORMS}

    # A flat picks list is resolved against the library by category.
    picks = data["picks"]
    flat_picks = picks.pop("__flat__", None) if isinstance(picks, dict) else None
    if flat_picks is not None:
        resolved: dict[str, list[str]] = {f: [] for f in FORMS}
        for ref in flat_picks:
            owner = next((r for r in rows if r["ref"] == ref), None)
            if owner is None:
                raise DomainError(409, f"Selected sample {ref} is not available (missing or withdrawn)")
            resolved[owner["growth_form"]].append(ref)
        picks = resolved

    # 3) Assemble the eight slots per form (explicit validation or optimization).
    coverage_rows: list[tuple] = []
    form_reports: dict[str, dict] = {}
    global_total = 0.0
    global_count = 0
    global_max = 0.0
    kit_core_rows: list[dict] = []

    for form in FORMS:
        form_rows = by_form[form]
        sealed_refs = sorted(r["ref"] for r in form_rows if r["sealed"])
        if picks is not None:
            if form not in picks:
                raise DomainError(422, f"picks must include all three leaf forms; missing {form}")
            chosen = _validate_explicit(form, form_rows, picks[form])
            per_ref, mean, farthest = score_selection(form_rows, chosen)
        else:
            chosen = optimize_form(form_rows)
            per_ref, mean, farthest = score_selection(form_rows, chosen)

        if len(chosen) != KIT_SIZE or len(set(chosen)) != KIT_SIZE:
            raise DomainError(422, f"{form} handover kit must contain exactly {KIT_SIZE} distinct samples")

        for ref in chosen:
            core = next(r for r in form_rows if r["ref"] == ref)
            kit_core_rows.append({name: core[name] for name in ("ref", "growth_form", *METRICS)})

        for row in form_rows:
            d = per_ref[row["ref"]]
            coverage_rows.append((form, row["ref"], d))
            global_total += d
            global_count += 1
            if d > global_max:
                global_max = d

        form_reports[form] = {
            "refs": chosen,
            "sealed_refs": sealed_refs,
            "average_distance": mean,
            "max_distance": farthest,
            "library_count": len(form_rows),
            "per_ref": per_ref,
        }

    global_average = global_total / global_count if global_count else 0.0
    digest = kit_hash(kit_core_rows)

    # 4) Persist the immutable handover record.
    header = conn.execute(
        "INSERT INTO handover_sets(code,status,actor,note,average_distance,max_distance,"
        "library_count,sample_hash) VALUES(%s,'active',%s,%s,%s,%s,%s,%s) RETURNING *",
        (code, actor, data["note"], global_average, global_max, global_count, digest),
    ).fetchone()
    set_id = header["id"]

    for form in FORMS:
        chosen = form_reports[form]["refs"]
        sealed_set = set(form_reports[form]["sealed_refs"])
        for slot, ref in enumerate(chosen, start=1):
            conn.execute(
                "INSERT INTO handover_set_items(set_id,growth_form,ref,slot,sealed) "
                "VALUES(%s,%s,%s,%s,%s)",
                (set_id, form, ref, slot, ref in sealed_set),
            )
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO handover_coverage(set_id,growth_form,ref,distance) VALUES(%s,%s,%s,%s)",
            [(set_id, f, ref, d) for f, ref, d in coverage_rows],
        )
    # Exactly one active kit at a time.
    conn.execute("UPDATE handover_sets SET status='superseded' WHERE status='active' AND id <> %s", (set_id,))

    return build_report(conn, header)


def _validate_explicit(form: str, form_rows: list[dict], refs: list[str]) -> list[str]:
    if len(refs) != KIT_SIZE:
        raise DomainError(422, f"{form}: handover kit must contain exactly {KIT_SIZE} samples, got {len(refs)}")
    if len(set(refs)) != len(refs):
        raise DomainError(422, f"{form}: handover kit contains duplicate sample numbers")
    by_ref = {r["ref"]: r for r in form_rows}
    for ref in refs:
        row = by_ref.get(ref)
        if row is None:
            raise DomainError(409, f"{form}: selected sample {ref} is not in the available same-form library")
    sealed_required = {r["ref"] for r in form_rows if r["sealed"]}
    missing = sorted(sealed_required - set(refs))
    if missing:
        raise DomainError(409, f"{form}: sealed samples must be carried as-is in the handover: {', '.join(missing)}")
    return refs


# --------------------------------------------------------------------------- #
# Reports
# --------------------------------------------------------------------------- #

def _form_report(conn, set_id: int, form: str, item_rows, coverage_rows) -> dict:
    items = [r for r in item_rows if r["growth_form"] == form]
    items.sort(key=lambda r: r["slot"])
    cov = [r for r in coverage_rows if r["growth_form"] == form]
    cov_by_ref = {r["ref"]: float(r["distance"]) for r in cov}
    distances = [
        {"ref": r["ref"], "distance": cov_by_ref[r["ref"]]}
        for r in sorted(cov, key=lambda r: r["ref"])
    ]
    values = [float(r["distance"]) for r in cov]
    average = sum(values) / len(values) if values else 0.0
    maximum = max(values) if values else 0.0
    refs = [r["ref"] for r in items]
    sealed_refs = sorted(r["ref"] for r in items if r["sealed"])
    sample_details = []
    for r in items:
        sample_details.append({
            "ref": r["ref"], "slot": r["slot"], "sealed": bool(r["sealed"]),
            "distance": cov_by_ref.get(r["ref"], 0.0),
        })
    return {
        "growth_form": form,
        "form": form,
        "refs": refs,
        "sample_refs": refs,
        "samples": refs,
        "selected": refs,
        "selected_refs": refs,
        "sample_numbers": refs,
        "items": sample_details,
        "sealed_refs": sealed_refs,
        "average_distance": average,
        "average": average,
        "avg_distance": average,
        "mean_distance": average,
        "mean": average,
        "max_distance": maximum,
        "maximum_distance": maximum,
        "max": maximum,
        "farthest_distance": maximum,
        "count": len(refs),
        "size": len(refs),
        "library_count": len(cov),
        "in_library_count": len(cov),
        "distances": distances,
    }


def build_report(conn, header) -> dict:
    set_id = header["id"]
    item_rows = conn.execute(
        "SELECT * FROM handover_set_items WHERE set_id=%s ORDER BY growth_form, slot", (set_id,)
    ).fetchall()
    coverage_rows = conn.execute(
        "SELECT * FROM handover_coverage WHERE set_id=%s ORDER BY growth_form, ref", (set_id,)
    ).fetchall()
    withdrawal_rows = conn.execute(
        "SELECT ref, actor, reason, withdrawn_at FROM sample_withdrawals WHERE batch=%s ORDER BY id",
        (header["code"],),
    ).fetchall()

    forms = {form: _form_report(conn, set_id, form, item_rows, coverage_rows) for form in FORMS}
    all_distances = [
        {"growth_form": r["growth_form"], "ref": r["ref"], "distance": float(r["distance"])}
        for r in coverage_rows
    ]
    all_refs = [r["ref"] for form in FORMS for r in [i for i in item_rows if i["growth_form"] == form]
                ]
    # Preserve slot order within each form.
    all_refs = []
    for form in FORMS:
        all_refs.extend(r["ref"] for r in sorted((i for i in item_rows if i["growth_form"] == form),
                                                 key=lambda r: r["slot"]))

    state = intake_state(conn) if header["status"] == "active" else None
    average = float(header["average_distance"])
    maximum = float(header["max_distance"])
    report = {
        "id": set_id,
        "set_id": set_id,
        "code": header["code"],
        "handover_code": header["code"],
        "handover": header["code"],
        "batch": header["code"],
        "status": header["status"],
        "actor": header["actor"],
        "submitted_by": header["actor"],
        "note": header["note"],
        "created_at": header["created_at"],
        "sample_hash": header["sample_hash"],
        "library_count": header["library_count"],
        "sample_count": len(item_rows),
        "withdrawn": [r["ref"] for r in withdrawal_rows],
        "withdrawals": [dict(r) for r in withdrawal_rows],
        "intake_status": state["status"] if state else "superseded",
        "intake_open": bool(state["intake_open"]) if state else False,
        "accepting_orders": bool(state["intake_open"]) if state else False,
        "paused_refs": state["paused_refs"] if state else [],
        "average_distance": average,
        "average": average,
        "avg_distance": average,
        "mean_distance": average,
        "mean": average,
        "max_distance": maximum,
        "maximum_distance": maximum,
        "max": maximum,
        "farthest_distance": maximum,
        "refs": all_refs,
        "sample_numbers": all_refs,
        "sample_refs": all_refs,
        "forms": forms,
        "sets": [
            {
                "growth_form": form,
                "refs": forms[form]["refs"],
                "average_distance": forms[form]["average_distance"],
                "max_distance": forms[form]["max_distance"],
                "library_count": forms[form]["library_count"],
            }
            for form in FORMS
        ],
        "items": [dict(r) for r in item_rows],
        "distances": all_distances,
    }
    report.update(forms)  # top-level fern/succulent/trailing reports
    return report


def list_sets(conn) -> list[dict]:
    rows = conn.execute(
        """
        SELECT h.id, h.code, h.status, h.actor, h.note, h.created_at,
               h.average_distance, h.max_distance, h.library_count, h.sample_hash,
               COUNT(*) AS item_count
        FROM handover_sets h
        LEFT JOIN handover_set_items i ON i.set_id = h.id
        GROUP BY h.id
        ORDER BY h.id DESC
        """
    ).fetchall()
    item_rows = conn.execute(
        "SELECT set_id, growth_form, ref, slot, sealed FROM handover_set_items "
        "ORDER BY growth_form, slot"
    ).fetchall()
    items_by_set: dict[int, list[dict]] = {}
    for item in item_rows:
        items_by_set.setdefault(item["set_id"], []).append(dict(item))
    paused_sets = {
        row["set_id"] for row in conn.execute(
            "SELECT DISTINCT i.set_id FROM handover_set_items i "
            "JOIN reference_shapes r ON r.ref = i.ref WHERE r.withdrawn_at IS NOT NULL"
        ).fetchall()
    }
    result = []
    for row in rows:
        item = dict(row)
        item["average"] = row["average_distance"]
        item["max"] = row["max_distance"]
        kit_items = sorted(items_by_set.get(row["id"], []),
                           key=lambda it: (FORMS.index(it["growth_form"]), it["slot"]))
        refs = [it["ref"] for it in kit_items]
        item["refs"] = refs
        item["sample_numbers"] = refs
        item["samples"] = refs
        item["items"] = kit_items
        if row["status"] == "active":
            item["intake_status"] = "paused" if row["id"] in paused_sets else "open"
        else:
            item["intake_status"] = "superseded"
        result.append(item)
    return result


def get_report(conn, code: str) -> dict:
    header = conn.execute("SELECT * FROM handover_sets WHERE code=%s", (code,)).fetchone()
    if header is None:
        raise DomainError(404, f"Handover set {code} not found")
    return build_report(conn, header)


def current_report(conn) -> dict | None:
    header = current_set(conn)
    return build_report(conn, header) if header else None
