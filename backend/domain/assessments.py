"""Persist QDA probabilities against the immutable pot evidence."""
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain import alerts, handover, origins, shape_classifier, shape_readings


def run(conn, code, handover_code=None):
    alert=alerts.get(conn,code)
    origins.pot(conn, alert["pot"], lock=True)
    alert=alerts.get(conn,code)
    if alert["status"]!="open":
        raise DomainError(409,"Pot correction is no longer open")
    if handover_code:
        # The judgment was accepted against a specific handover kit; use that
        # immutable eight-per-form set even after a newer handover superseded it.
        samples=handover.kit_samples(conn, handover_code)
    else:
        samples=shape_readings.samples(conn)
    ranked,digest=shape_classifier.explain(alert,samples)
    return conn.execute(
        "INSERT INTO shape_assessments(alert,options,captures,sample_hash,handover_code) "
        "VALUES(%s,%s,%s,%s,%s) RETURNING *",
        (code,Jsonb(ranked),len(samples),digest,handover_code),
    ).fetchone()


def get(conn,ident):
    row=conn.execute("SELECT * FROM shape_assessments WHERE id=%s",(ident,)).fetchone()
    if row is None:
        raise DomainError(404,"Shape comparison not found")
    return row
