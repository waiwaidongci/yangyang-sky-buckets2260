from uuid import uuid4

from psycopg.types.json import Jsonb


TABLE_SUMMARY = """id, name, boundaries, status, suspension_reason, source_run_id,
created_at, updated_at"""

COMPARISON_SUMMARY = """id, name, table_id, dataset_id, parameters, report, handoff,
handed_off_at, overbooked, completed_at, verification, restored_at, created_at"""


def insert_table(conn, name, boundaries, source_run_id, actor_id):
    item = conn.execute(
        f"""INSERT INTO band_tables(id,name,boundaries,source_run_id,created_by)
        VALUES (%s,%s,%s,%s,%s) ON CONFLICT(name) DO NOTHING
        RETURNING {TABLE_SUMMARY}""",
        (uuid4(), name, Jsonb(list(boundaries)), source_run_id, actor_id),
    ).fetchone()
    if item:
        return item, True
    return conn.execute(f"SELECT {TABLE_SUMMARY} FROM band_tables WHERE name=%s", (name,)).fetchone(), False


def table(conn, table_id, lock=False):
    statement = "SELECT * FROM band_tables WHERE id=%s"
    if lock:
        statement += " FOR UPDATE"
    return conn.execute(statement, (table_id,)).fetchone()


def tables(conn, limit, offset, status=None):
    query = f"SELECT {TABLE_SUMMARY} FROM band_tables"
    args = ()
    if status is not None:
        query += " WHERE status=%s"
        args = (status,)
    return conn.execute(query + " ORDER BY created_at DESC,id DESC LIMIT %s OFFSET %s", (*args, limit, offset)).fetchall()


def set_table_status(conn, table_id, status, reason, actor_id):
    return conn.execute(
        f"""UPDATE band_tables SET status=%s, suspension_reason=%s, suspended_by=%s,
        updated_at=now() WHERE id=%s RETURNING {TABLE_SUMMARY}""",
        (status, reason, actor_id, table_id),
    ).fetchone()


def insert_comparison(conn, values):
    item = conn.execute(
        f"""INSERT INTO comparisons(id,name,table_id,dataset_id,created_by,request_key,parameters,report,handoff)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(name) DO NOTHING
        RETURNING {COMPARISON_SUMMARY}""",
        (
            uuid4(), values["name"], values["table_id"], values["dataset_id"], values["actor_id"],
            values["request_key"], Jsonb(values["parameters"]), Jsonb(values["report"]),
            Jsonb(values["handoff"]) if values["handoff"] is not None else None,
        ),
    ).fetchone()
    if item:
        return item, True
    return conn.execute(
        f"SELECT {COMPARISON_SUMMARY} FROM comparisons WHERE name=%s", (values["name"],),
    ).fetchone(), False


def comparison(conn, comparison_id, lock=False):
    statement = "SELECT * FROM comparisons WHERE id=%s"
    if lock:
        statement += " FOR UPDATE"
    return conn.execute(statement, (comparison_id,)).fetchone()


def comparisons(conn, limit, offset):
    return conn.execute(
        f"SELECT {COMPARISON_SUMMARY} FROM comparisons ORDER BY created_at DESC,id DESC LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()


def update_comparison(conn, comparison_id, **fields):
    columns = ", ".join(f"{name}=%s" for name in fields)
    return conn.execute(
        f"UPDATE comparisons SET {columns} WHERE id=%s RETURNING {COMPARISON_SUMMARY}",
        (*fields.values(), comparison_id),
    ).fetchone()


def readings(conn, comparison_id):
    return conn.execute(
        """SELECT observation_id AS id, light_umol, shade_pct, received_at
        FROM late_readings WHERE comparison_id=%s ORDER BY observation_id""",
        (comparison_id,),
    ).fetchall()


def insert_reading(conn, comparison_id, reading):
    return conn.execute(
        """INSERT INTO late_readings(comparison_id,observation_id,light_umol,shade_pct)
        VALUES (%s,%s,%s,%s) ON CONFLICT(comparison_id,observation_id) DO NOTHING
        RETURNING observation_id AS id, light_umol, shade_pct, received_at""",
        (comparison_id, reading["id"], reading["light_umol"], reading["shade_pct"]),
    ).fetchone()


def readings_for_table(conn, table_id):
    return conn.execute(
        """SELECT c.id AS comparison_id, r.observation_id AS id, r.light_umol, r.received_at
        FROM late_readings r JOIN comparisons c ON c.id=r.comparison_id
        WHERE c.table_id=%s AND c.completed_at IS NOT NULL
        ORDER BY r.observation_id""",
        (table_id,),
    ).fetchall()
