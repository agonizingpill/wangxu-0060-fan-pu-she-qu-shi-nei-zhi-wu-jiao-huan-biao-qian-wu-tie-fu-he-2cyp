"""Non-destructive observable plant shape measurements and reference labels."""
from typing import Annotated

from pydantic import BaseModel, Field

from domain.origins import CODE, GrowthForm

Fraction = Annotated[float, Field(ge=0,le=1,allow_inf_nan=False)]
METRICS = ("leaflet_ratio","thickness","edge_variation")
CORE_COLUMNS = "ref, growth_form, leaflet_ratio, thickness, edge_variation"


class Descriptor(BaseModel):
    leaflet_ratio: Fraction
    thickness: Fraction
    edge_variation: Fraction


class Reference(Descriptor):
    ref: str = Field(pattern=CODE)
    growth_form: GrowthForm


def vector(row):
    return [row[name] for name in METRICS]


def add(conn,row):
    return conn.execute(
        "INSERT INTO reference_shapes(ref,growth_form,leaflet_ratio,thickness,edge_variation) "
        "VALUES(%s,%s,%s,%s,%s) RETURNING *",
        (row.ref,row.growth_form,row.leaflet_ratio,row.thickness,row.edge_variation)).fetchone()


def samples(conn):
    """Canonical training rows (five measurement columns), ordered by ref."""
    return conn.execute(f"SELECT {CORE_COLUMNS} FROM reference_shapes ORDER BY ref").fetchall()


def all_rows(conn):
    """Every library reference with sealing/withdrawal state."""
    return conn.execute("SELECT * FROM reference_shapes ORDER BY ref").fetchall()


def get(conn, ref, *, lock=False):
    sql = "SELECT * FROM reference_shapes WHERE ref=%s"
    row = conn.execute(sql + (" FOR UPDATE" if lock else ""), (ref,)).fetchone()
    if row is None:
        from core.errors import DomainError
        raise DomainError(404, "Reference sample not found")
    return row
