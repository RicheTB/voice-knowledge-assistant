"""Deterministic PG17 catalog fingerprints shared by local delivery tools.

Public API: snapshot_catalog(conn) -> dict (JSON serializable counts/hashes).
Only psycopg and the standard library are required. Load this sibling by file
path with importlib, including under python -I; do not depend on sys.path.

All non-system/non-temporary schemas are included. Owners and ACLs are excluded
to match pg_dump/pg_restore --no-owner --no-privileges. This is a database schema
snapshot, not a backup of cluster roles, server configuration or tablespaces.

The caller owns quiescence and the connection. Use an idle connection or an
existing REPEATABLE READ/SERIALIZABLE read-write transaction. An idle connection
gets a repeatable-read transaction here. Every local GUC and TEMP object is
rolled back in our transaction/savepoint; caller writes are never committed or
rolled back. Read-only transactions fail closed: CHECK canonicalization requires
TEMP DDL, but never changes a persistent object or evaluates table rows.
"""

import hashlib
import json
from uuid import uuid4

from psycopg import sql
from psycopg.pq import TransactionStatus
from psycopg.rows import tuple_row

_SCOPE = "n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'"

# No object OIDs enter the digest: dependencies use qualified names/deparsed SQL.
# ORDER BY is handled in Python as a bytewise ordering, independent of collation.
_QUERIES = {
    "schemas": f"SELECT n.nspname FROM pg_namespace n WHERE {_SCOPE}",
    "relations": f"""
        SELECT n.nspname,c.relname,c.relkind,c.relpersistence,c.relrowsecurity,
               c.relforcerowsecurity,c.relreplident,c.relispartition,
               am.amname,ts.spcname,c.reloptions,
               CASE WHEN c.relkind='p' THEN pg_get_partkeydef(c.oid) END,
               pg_get_expr(c.relpartbound,c.oid,false)
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_am am ON am.oid=c.relam
        LEFT JOIN pg_tablespace ts ON ts.oid=c.reltablespace WHERE {_SCOPE}
    """,
    "columns": f"""
        SELECT n.nspname,c.relname,
               row_number() OVER (PARTITION BY c.oid ORDER BY a.attnum),
               a.attname,format_type(a.atttypid,a.atttypmod),a.attnotnull,
               a.attidentity,a.attgenerated,pg_get_expr(d.adbin,d.adrelid,false),
               cn.nspname,coll.collname,a.attstorage,a.attcompression,a.attstattarget,
               a.attoptions,a.attfdwoptions
        FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum
        LEFT JOIN pg_collation coll ON coll.oid=a.attcollation
        LEFT JOIN pg_namespace cn ON cn.oid=coll.collnamespace
        WHERE ({_SCOPE}) AND c.relkind IN ('r','p','v','m','f')
              AND a.attnum>0 AND NOT a.attisdropped
    """,
    "indexes": f"""
        SELECT n.nspname,c.relname,ic.relname,pg_get_indexdef(i.indexrelid,0,false),
               pg_get_expr(i.indpred,i.indrelid,false),i.indisunique,i.indnullsnotdistinct,
               i.indisprimary,i.indisexclusion,i.indimmediate,i.indisclustered,
               i.indisvalid,i.indisready,i.indislive,i.indisreplident
        FROM pg_index i JOIN pg_class c ON c.oid=i.indrelid
        JOIN pg_class ic ON ic.oid=i.indexrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace WHERE {_SCOPE}
    """,
    "functions": f"""
        SELECT n.nspname,p.proname,pg_get_function_identity_arguments(p.oid),p.prokind,
               CASE WHEN p.prokind<>'a' THEN pg_get_functiondef(p.oid) END,
               l.lanname,pg_get_function_result(p.oid),pg_get_function_arguments(p.oid),
               p.prosrc,p.probin,p.proconfig,p.provolatile,p.proparallel,p.proisstrict,
               p.prosecdef,p.proleakproof,p.proretset,p.procost::text,p.prorows::text,
               p.prosupport::regproc::text
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        JOIN pg_language l ON l.oid=p.prolang WHERE {_SCOPE}
    """,
    "aggregates": f"""
        SELECT n.nspname,p.proname,pg_get_function_identity_arguments(p.oid),
               a.aggkind,a.aggnumdirectargs,a.aggtransfn::regproc::text,
               a.aggfinalfn::regproc::text,a.aggcombinefn::regproc::text,
               a.aggserialfn::regproc::text,a.aggdeserialfn::regproc::text,
               a.aggmtransfn::regproc::text,a.aggminvtransfn::regproc::text,
               a.aggmfinalfn::regproc::text,a.aggfinalextra,a.aggmfinalextra,
               a.aggfinalmodify,a.aggmfinalmodify,a.aggsortop::regoperator::text,
               a.aggtranstype::regtype::text,a.aggtransspace,
               a.aggmtranstype::regtype::text,a.aggmtransspace,a.agginitval,a.aggminitval
        FROM pg_aggregate a JOIN pg_proc p ON p.oid=a.aggfnoid
        JOIN pg_namespace n ON n.oid=p.pronamespace WHERE {_SCOPE}
    """,
    "triggers": f"""
        SELECT n.nspname,c.relname,t.tgname,t.tgenabled,t.tgisinternal,
               pg_get_triggerdef(t.oid,false)
        FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE ({_SCOPE}) AND NOT t.tgisinternal
    """,
    # Internal RI/recheck trigger names include object OIDs, so neither tgname
    # nor raw pg_get_triggerdef belongs in this fingerprint. Use the owning
    # constraint, both relations, function signature and trigger event/type as
    # its logical identity. Keep a multiset (not a name-keyed dict), including
    # actual execution/deferral state, so missing or disabled triggers differ.
    "internal_triggers": f"""
        SELECT n.nspname,c.relname,
               kn.nspname,kc.relname,k.conname,k.contype,fn.nspname,fc.relname,
               pn.nspname,p.proname,pg_get_function_identity_arguments(p.oid),
               t.tgtype,t.tgenabled,t.tgdeferrable,t.tginitdeferred,
               rn.nspname,rc.relname,ixn.nspname,ix.relname,
               ARRAY(SELECT a.attname FROM unnest(t.tgattr::smallint[])
                     WITH ORDINALITY x(num,pos) JOIN pg_attribute a
                     ON a.attrelid=t.tgrelid AND a.attnum=x.num ORDER BY x.pos),
               t.tgnargs,encode(t.tgargs,'hex'),pg_get_expr(t.tgqual,t.tgrelid,false),
               t.tgoldtable,t.tgnewtable,
               ptn.nspname,ptc.relname,ptk.conname,ptpn.nspname,ptp.proname,
               pg_get_function_identity_arguments(ptp.oid),pt.tgtype
        FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_proc p ON p.oid=t.tgfoid JOIN pg_namespace pn ON pn.oid=p.pronamespace
        LEFT JOIN pg_constraint k ON k.oid=t.tgconstraint
        LEFT JOIN pg_namespace kn ON kn.oid=k.connamespace
        LEFT JOIN pg_class kc ON kc.oid=k.conrelid
        LEFT JOIN pg_class fc ON fc.oid=k.confrelid
        LEFT JOIN pg_namespace fn ON fn.oid=fc.relnamespace
        LEFT JOIN pg_class rc ON rc.oid=t.tgconstrrelid
        LEFT JOIN pg_namespace rn ON rn.oid=rc.relnamespace
        LEFT JOIN pg_class ix ON ix.oid=t.tgconstrindid
        LEFT JOIN pg_namespace ixn ON ixn.oid=ix.relnamespace
        LEFT JOIN pg_trigger pt ON pt.oid=t.tgparentid
        LEFT JOIN pg_class ptc ON ptc.oid=pt.tgrelid
        LEFT JOIN pg_namespace ptn ON ptn.oid=ptc.relnamespace
        LEFT JOIN pg_constraint ptk ON ptk.oid=pt.tgconstraint
        LEFT JOIN pg_proc ptp ON ptp.oid=pt.tgfoid
        LEFT JOIN pg_namespace ptpn ON ptpn.oid=ptp.pronamespace
        WHERE ({_SCOPE}) AND t.tgisinternal
    """,
    "views": f"""
        SELECT n.nspname,c.relname,c.relkind,pg_get_viewdef(c.oid,false),c.relispopulated
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE ({_SCOPE}) AND c.relkind IN ('v','m')
    """,
    "rules": f"""
        SELECT n.nspname,c.relname,r.rulename,r.ev_enabled,pg_get_ruledef(r.oid,false)
        FROM pg_rewrite r JOIN pg_class c ON c.oid=r.ev_class
        JOIN pg_namespace n ON n.oid=c.relnamespace WHERE {_SCOPE}
    """,
    "sequences": f"""
        SELECT n.nspname,c.relname,s.seqtypid::regtype::text,s.seqstart,s.seqincrement,
               s.seqmax,s.seqmin,s.seqcache,s.seqcycle,pn.nspname,pc.relname,a.attname,d.deptype
        FROM pg_sequence s JOIN pg_class c ON c.oid=s.seqrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_depend d ON d.classid='pg_class'::regclass AND d.objid=c.oid
             AND d.refclassid='pg_class'::regclass AND d.deptype IN ('a','i')
        LEFT JOIN pg_class pc ON pc.oid=d.refobjid
        LEFT JOIN pg_namespace pn ON pn.oid=pc.relnamespace
        LEFT JOIN pg_attribute a ON a.attrelid=pc.oid AND a.attnum=d.refobjsubid
        WHERE {_SCOPE}
    """,
    "inheritance": f"""
        SELECT n.nspname,c.relname,pn.nspname,p.relname,i.inhseqno,i.inhdetachpending
        FROM pg_inherits i JOIN pg_class c ON c.oid=i.inhrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_class p ON p.oid=i.inhparent JOIN pg_namespace pn ON pn.oid=p.relnamespace
        WHERE {_SCOPE}
    """,
    "policies": f"""
        SELECT n.nspname,c.relname,p.polname,p.polcmd,p.polpermissive,
               ARRAY(SELECT CASE WHEN role_oid=0 THEN 'PUBLIC' ELSE r.rolname END
                     FROM unnest(p.polroles) role_oid LEFT JOIN pg_roles r ON r.oid=role_oid
                     ORDER BY 1),
               pg_get_expr(p.polqual,p.polrelid,false),pg_get_expr(p.polwithcheck,p.polrelid,false)
        FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace WHERE {_SCOPE}
    """,
    "extensions": """
        SELECT e.extname,e.extversion,n.nspname,e.extrelocatable,
               ARRAY(SELECT format('%I.%I',cn.nspname,c.relname)
                     FROM unnest(e.extconfig) WITH ORDINALITY x(oid,pos)
                     JOIN pg_class c ON c.oid=x.oid JOIN pg_namespace cn ON cn.oid=c.relnamespace
                     ORDER BY x.pos),e.extcondition
        FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace
    """,
}

_CONSTRAINTS = f"""
    SELECT k.oid,k.conrelid,n.nspname,c.relname,k.conname,k.contype,
           k.convalidated,k.condeferrable,k.condeferred,k.connoinherit,
           k.conislocal,k.coninhcount,tn.nspname,ty.typname,
           pn.nspname,pc.relname,pk.conname,
           pg_get_constraintdef(k.oid,false),pg_get_expr(k.conbin,k.conrelid,false)
    FROM pg_constraint k JOIN pg_namespace n ON n.oid=k.connamespace
    LEFT JOIN pg_class c ON c.oid=k.conrelid
    LEFT JOIN pg_type ty ON ty.oid=k.contypid LEFT JOIN pg_namespace tn ON tn.oid=ty.typnamespace
    LEFT JOIN pg_constraint pk ON pk.oid=k.conparentid
    LEFT JOIN pg_class pc ON pc.oid=pk.conrelid LEFT JOIN pg_namespace pn ON pn.oid=pc.relnamespace
    WHERE {_SCOPE}
"""


def _digest(rows):
    values = sorted(json.dumps(row, ensure_ascii=False, separators=(",", ":")) for row in rows)
    encoded = json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()
    return {"count": len(values), "sha256": hashlib.sha256(encoded).hexdigest()}


def _check_expression(cur, table, expression):
    """Reparse to a deparser fixed point. No textual stripping/reassociation.

    pg_dump's CHECK text may reparse left-associated AND nodes into a flatter
    tree. Applying the same PG parser on both sides handles this without
    pretending that removing parentheses (especially around OR) is safe.
    NOT VALID on an empty LIKE table avoids evaluation or persistent writes.
    """
    constraint = sql.Identifier("snapshot_check")
    for _ in range(8):
        cur.execute(
            sql.SQL("ALTER TABLE {} ADD CONSTRAINT {} CHECK ({}) NOT VALID").format(
                table, constraint, sql.SQL(expression)
            )
        )
        cur.execute(
            "SELECT pg_get_expr(conbin,conrelid,false) FROM pg_constraint "
            "WHERE conrelid=%s::regclass AND conname='snapshot_check'",
            (table.as_string(cur),),
        )
        normalized = cur.fetchone()[0]
        cur.execute(sql.SQL("ALTER TABLE {} DROP CONSTRAINT {}").format(table, constraint))
        if normalized == expression:
            return normalized
        expression = normalized
    raise RuntimeError("catalog_check_normalization_not_converged")


def snapshot_catalog(conn, *, catalog_state_locked=False) -> dict:
    """Return versioned counts/hashes; raise on unsupported PG or normalization failure.

    ``catalog_state_locked`` is reserved for migration backup binding, where the
    caller holds SHARE locks on every pg_catalog base table. Those locks make a
    READ COMMITTED transaction stable while this legacy normalizer creates its
    rollback-only temporary tables on the same connection.
    """
    idle = conn.info.transaction_status == TransactionStatus.IDLE
    with conn.transaction(force_rollback=True), conn.cursor(row_factory=tuple_row) as cur:
        if idle:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        cur.execute("SHOW transaction_isolation")
        isolation = cur.fetchone()[0]
        allowed_isolation = {"repeatable read", "serializable"}
        if catalog_state_locked:
            allowed_isolation.add("read committed")
        if isolation not in allowed_isolation:
            raise RuntimeError("catalog_requires_repeatable_read")
        cur.execute("SHOW transaction_read_only")
        if cur.fetchone()[0] != "off":
            raise RuntimeError("catalog_requires_read_write_transaction_for_temp_ddl")
        cur.execute("SHOW server_version_num")
        if int(cur.fetchone()[0]) // 10000 != 17:
            raise RuntimeError("catalog_requires_pg17")
        cur.execute("SET LOCAL search_path = pg_catalog")
        cur.execute("SET LOCAL timezone = 'UTC'")
        cur.execute("SET LOCAL datestyle = 'ISO, YMD'")
        cur.execute("SET LOCAL intervalstyle = 'postgres'")
        result = {
            "schema_version": 2,
            "normalization": "pg17-temp-check-fixed-point-v1",
            "scope": "non_system_non_temporary_schemas",
            "excluded": ["owner", "acl"],
            "objects": {},
        }
        for category, query in _QUERIES.items():
            cur.execute(query)
            result["objects"][category] = _digest(cur.fetchall())
        cur.execute(_CONSTRAINTS)
        constraints = cur.fetchall()
        normalized, tables = [], {}
        for row in constraints:
            oid, relation, schema, name, *fields = row
            definition, expression = fields[-2:]
            if fields[1] == "c" and relation:
                if relation not in tables:
                    table = sql.Identifier("pg_temp", "vka_catalog_" + uuid4().hex)
                    cur.execute(
                        sql.SQL("CREATE TEMP TABLE {} (LIKE {})").format(
                            table, sql.Identifier(schema, name)
                        )
                    )
                    tables[relation] = table
                definition = _check_expression(cur, tables[relation], expression)
            normalized.append([schema, name, *fields[:-2], definition])
        result["objects"]["constraints"] = _digest(normalized)
        result["sha256"] = hashlib.sha256(
            json.dumps(result, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
        return result
