"""Read-only, deterministic PostgreSQL 17 catalog projection for migrations.

Unlike ``scripts/pg_snapshot.py``, this module never creates temporary objects
or normalizes expressions by executing DDL. The caller owns a read-only
REPEATABLE READ (or SERIALIZABLE) transaction and the connection lifecycle.
Every projection is a read-only SELECT over ``pg_catalog``; named cursors keep
client-side buffering bounded while rows are collected.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import psycopg
from psycopg.conninfo import make_conninfo

_SCOPE = "n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'"

_SECTIONS = (
    "schemas",
    "relations",
    "columns",
    "indexes",
    "functions",
    "aggregates",
    "triggers",
    "internal_triggers",
    "views",
    "rules",
    "sequences",
    "inheritance",
    "policies",
    "extensions",
    "constraints",
    "types",
    "type_labels",
)
_MAX_SECTION_ROWS = 10_000
_MAX_PROJECTION_BYTES = 64 * 1024**2
_MAX_ROW_BYTES = 64 * 1024**2
_ATTRIBUTE_OPTIONS_EXPRESSION = """(
                   SELECT pg_catalog.array_agg(
                       attribute_option.value ORDER BY attribute_option.ordinality
                   )
                   FROM pg_catalog.unnest(a.attoptions) WITH ORDINALITY
                        AS attribute_option(value, ordinality)
                   WHERE pg_catalog.split_part(attribute_option.value, '=', 1)
                         <> 'pg_attver'
               )"""


def _word_at(text: str, index: int, word: str) -> bool:
    end = index + len(word)
    return (
        text[index:end].upper() == word
        and (index == 0 or not (text[index - 1].isalnum() or text[index - 1] in "_$"))
        and (end == len(text) or not (text[end].isalnum() or text[end] in "_$"))
    )


def _split_boolean(text: str, keyword: str) -> list[str]:
    """Split a CHECK expression at top-level boolean operators only."""
    parts, start = [], 0
    depth = 0
    case_depth = 0
    between_pending = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char in "'\"":
            quote = char
            index += 1
            while index < len(text):
                if text[index] == "\\" and index + 1 < len(text):
                    index += 2
                elif text[index] == quote:
                    if index + 1 < len(text) and text[index + 1] == quote:
                        index += 2
                    else:
                        index += 1
                        break
                else:
                    index += 1
            continue
        if char == "$":
            delimiter_end = text.find("$", index + 1)
            if delimiter_end >= 0:
                tag = text[index : delimiter_end + 1]
                if all(ch.isalnum() or ch == "_" for ch in tag[1:-1]):
                    close = text.find(tag, delimiter_end + 1)
                    if close < 0:
                        raise ValueError("migration_snapshot_invalid")
                    index = close + len(tag)
                    continue
        if char == "(":
            depth += 1
            index += 1
            continue
        if char == ")":
            depth -= 1
            if depth < 0:
                raise ValueError("migration_snapshot_invalid")
            index += 1
            continue
        if char.isalpha() or char == "_":
            end = index + 1
            while end < len(text) and (text[end].isalnum() or text[end] in "_$"):
                end += 1
            word = text[index:end].upper()
            if word == "CASE":
                case_depth += 1
            elif word == "END" and case_depth:
                case_depth -= 1
            elif depth == 0 and case_depth == 0 and word == "BETWEEN":
                between_pending += 1
            elif depth == 0 and case_depth == 0 and word == keyword:
                if word == "AND" and between_pending:
                    between_pending -= 1
                else:
                    parts.append(text[start:index].strip())
                    start = end
            index = end
            continue
        index += 1
    if depth != 0 or case_depth != 0:
        raise ValueError("migration_snapshot_invalid")
    if not parts:
        return [text.strip()]
    parts.append(text[start:].strip())
    if any(not part for part in parts):
        raise ValueError("migration_snapshot_invalid")
    return parts


def _outer_parentheses(text: str) -> bool:
    if len(text) < 2 or text[0] != "(":
        return False
    depth = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char in "'\"":
            quote = char
            index += 1
            while index < len(text):
                if text[index] == "\\" and index + 1 < len(text):
                    index += 2
                elif text[index] == quote:
                    if index + 1 < len(text) and text[index + 1] == quote:
                        index += 2
                    else:
                        index += 1
                        break
                else:
                    index += 1
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0 and index != len(text) - 1:
                return False
            if depth < 0:
                return False
        index += 1
    return depth == 0


def canonical_check_expression(expression: str) -> list[Any]:
    """Canonicalize CHECK boolean grouping while preserving OR/NOT semantics.

    PostgreSQL's pg_dump round trip may flatten associative AND nodes in the
    stored expression tree. This read-only normalizer flattens only AND nodes;
    it retains operand order, OR grouping, NOT, quoted text, CASE bodies and
    BETWEEN's internal AND. Other expression syntax remains an opaque atom.
    """
    if type(expression) is not str or not expression.strip():
        raise ValueError("migration_catalog_constraint_invalid")
    # The hand-written lexer deliberately does not interpret quoted identifiers
    # or escaped strings. Preserve them byte-for-byte instead of risking a
    # false semantic match; fixed-profile constraints needing normalization use
    # plain identifiers and numeric/boolean literals.
    if '"' in expression or "\\" in expression:
        return ["RAW", expression]

    def normalize(value: str, depth: int = 0) -> list[Any]:
        if depth > 128:
            raise ValueError("migration_catalog_constraint_limit")
        value = value.strip()
        while _outer_parentheses(value):
            value = value[1:-1].strip()
        disjunction = _split_boolean(value, "OR")
        if len(disjunction) > 1:
            return ["OR", *(normalize(part, depth + 1) for part in disjunction)]
        conjunction = _split_boolean(value, "AND")
        if len(conjunction) > 1:
            children = []
            for part in conjunction:
                child = normalize(part, depth + 1)
                children.extend(child[1:] if child[0] == "AND" else [child])
            return ["AND", *children]
        if _word_at(value, 0, "NOT"):
            return ["NOT", normalize(value[len("NOT") :], depth + 1)]
        return ["EXPR", value]

    return normalize(expression)


def _function_reference(oid_expression: str) -> str:
    """Build a name-tuple projection for a function OID, never regproc text."""
    return f"""
        CASE WHEN ({oid_expression})::pg_catalog.oid=0::pg_catalog.oid THEN NULL ELSE (
            SELECT pg_catalog.jsonb_build_array(
                fn_ns.nspname, fn.proname, fn.prokind,
                COALESCE((
                    SELECT pg_catalog.jsonb_agg(
                        pg_catalog.jsonb_build_array(arg_ns.nspname, arg_type.typname)
                        ORDER BY arg.ordinality
                    )
                    FROM pg_catalog.unnest(fn.proargtypes::pg_catalog.oid[])
                         WITH ORDINALITY AS arg(type_oid, ordinality)
                    JOIN pg_catalog.pg_type AS arg_type ON arg_type.oid=arg.type_oid
                    JOIN pg_catalog.pg_namespace AS arg_ns
                      ON arg_ns.oid=arg_type.typnamespace
                ), '[]'::pg_catalog.jsonb)
            )
            FROM pg_catalog.pg_proc AS fn
            JOIN pg_catalog.pg_namespace AS fn_ns ON fn_ns.oid=fn.pronamespace
            WHERE fn.oid=({oid_expression})::pg_catalog.oid
        ) END
    """


_QUERIES: dict[str, str] = {
    "schemas": f"""
        SELECT n.nspname
        FROM pg_catalog.pg_namespace AS n
        WHERE {_SCOPE}
    """,
    "relations": f"""
        SELECT n.nspname,c.relname,c.relkind,c.relpersistence,c.relrowsecurity,
               c.relforcerowsecurity,c.relreplident,c.relispartition,
               am.amname,ts.spcname,c.reloptions,
               CASE WHEN c.relkind='p'
                    THEN pg_catalog.pg_get_partkeydef(c.oid) END,
               pg_catalog.pg_get_expr(c.relpartbound,c.oid,false)
        FROM pg_catalog.pg_class AS c
        JOIN pg_catalog.pg_namespace AS n ON n.oid=c.relnamespace
        LEFT JOIN pg_catalog.pg_am AS am ON am.oid=c.relam
        LEFT JOIN pg_catalog.pg_tablespace AS ts ON ts.oid=c.reltablespace
        WHERE {_SCOPE}
    """,
    "columns": f"""
        SELECT n.nspname,c.relname,
               row_number() OVER (PARTITION BY c.oid ORDER BY a.attnum),
               a.attname,pg_catalog.format_type(a.atttypid,a.atttypmod),a.attnotnull,
               a.attidentity,a.attgenerated,
               pg_catalog.pg_get_expr(d.adbin,d.adrelid,false),
               cn.nspname,coll.collname,a.attstorage,a.attcompression,a.attstattarget,
               -- pg_attver is PostgreSQL-internal version metadata, not portable DDL.
               {_ATTRIBUTE_OPTIONS_EXPRESSION},
               a.attfdwoptions
        FROM pg_catalog.pg_attribute AS a
        JOIN pg_catalog.pg_class AS c ON c.oid=a.attrelid
        JOIN pg_catalog.pg_namespace AS n ON n.oid=c.relnamespace
        LEFT JOIN pg_catalog.pg_attrdef AS d
          ON d.adrelid=c.oid AND d.adnum=a.attnum
        LEFT JOIN pg_catalog.pg_collation AS coll ON coll.oid=a.attcollation
        LEFT JOIN pg_catalog.pg_namespace AS cn ON cn.oid=coll.collnamespace
        WHERE ({_SCOPE}) AND c.relkind IN ('r','p','v','m','f')
              AND a.attnum>0 AND NOT a.attisdropped
    """,
    "indexes": f"""
        SELECT n.nspname,c.relname,ic.relname,
               pg_catalog.pg_get_indexdef(i.indexrelid,0,false),
               pg_catalog.pg_get_expr(i.indpred,i.indrelid,false),
               i.indisunique,i.indnullsnotdistinct,i.indisprimary,i.indisexclusion,
               i.indimmediate,i.indisclustered,i.indisvalid,i.indisready,i.indislive,
               i.indisreplident
        FROM pg_catalog.pg_index AS i
        JOIN pg_catalog.pg_class AS c ON c.oid=i.indrelid
        JOIN pg_catalog.pg_class AS ic ON ic.oid=i.indexrelid
        JOIN pg_catalog.pg_namespace AS n ON n.oid=c.relnamespace
        WHERE {_SCOPE}
    """,
    "functions": f"""
        SELECT n.nspname,p.proname,
               pg_catalog.pg_get_function_identity_arguments(p.oid),p.prokind,
               CASE WHEN p.prokind<>'a' THEN pg_catalog.pg_get_functiondef(p.oid) END,
               l.lanname,pg_catalog.pg_get_function_result(p.oid),
               pg_catalog.pg_get_function_arguments(p.oid),p.prosrc,p.probin,
               p.proconfig,p.provolatile,p.proparallel,p.proisstrict,p.prosecdef,
               p.proleakproof,p.proretset,p.procost::text,p.prorows::text,
               p.prosupport::regproc::text
        FROM pg_catalog.pg_proc AS p
        JOIN pg_catalog.pg_namespace AS n ON n.oid=p.pronamespace
        JOIN pg_catalog.pg_language AS l ON l.oid=p.prolang
        WHERE {_SCOPE}
    """,
    "aggregates": f"""
        SELECT n.nspname,p.proname,
               pg_catalog.pg_get_function_identity_arguments(p.oid),
               a.aggkind,a.aggnumdirectargs,
               a.aggtransfn::regproc::text,a.aggfinalfn::regproc::text,
               a.aggcombinefn::regproc::text,a.aggserialfn::regproc::text,
               a.aggdeserialfn::regproc::text,a.aggmtransfn::regproc::text,
               a.aggminvtransfn::regproc::text,a.aggmfinalfn::regproc::text,
               a.aggfinalextra,a.aggmfinalextra,a.aggfinalmodify,a.aggmfinalmodify,
               a.aggsortop::regoperator::text,
               a.aggtranstype::regtype::text,a.aggtransspace,
               a.aggmtranstype::regtype::text,a.aggmtransspace,
               a.agginitval,a.aggminitval
        FROM pg_catalog.pg_aggregate AS a
        JOIN pg_catalog.pg_proc AS p ON p.oid=a.aggfnoid
        JOIN pg_catalog.pg_namespace AS n ON n.oid=p.pronamespace
        WHERE {_SCOPE}
    """,
    "triggers": f"""
        SELECT n.nspname,c.relname,t.tgname,t.tgenabled,t.tgisinternal,
               pg_catalog.pg_get_triggerdef(t.oid,false)
        FROM pg_catalog.pg_trigger AS t
        JOIN pg_catalog.pg_class AS c ON c.oid=t.tgrelid
        JOIN pg_catalog.pg_namespace AS n ON n.oid=c.relnamespace
        WHERE ({_SCOPE}) AND NOT t.tgisinternal
    """,
    # Internal trigger names include OIDs. Keep a logical, name-based multiset.
    "internal_triggers": f"""
        SELECT n.nspname,c.relname,
               kn.nspname,kc.relname,k.conname,k.contype,fn.nspname,fc.relname,
               pn.nspname,p.proname,
               pg_catalog.pg_get_function_identity_arguments(p.oid),
               t.tgtype,t.tgenabled,t.tgdeferrable,t.tginitdeferred,
               rn.nspname,rc.relname,ixn.nspname,ix.relname,
               ARRAY(
                   SELECT a.attname
                   FROM pg_catalog.unnest(t.tgattr::pg_catalog.int2[])
                        WITH ORDINALITY AS x(num,pos)
                   JOIN pg_catalog.pg_attribute AS a
                     ON a.attrelid=t.tgrelid AND a.attnum=x.num
                   ORDER BY x.pos
               ),
               t.tgnargs,encode(t.tgargs,'hex'),
               pg_catalog.pg_get_expr(t.tgqual,t.tgrelid,false),
               t.tgoldtable,t.tgnewtable,
               ptn.nspname,ptc.relname,ptk.conname,ptpn.nspname,ptp.proname,
               pg_catalog.pg_get_function_identity_arguments(ptp.oid),pt.tgtype
        FROM pg_catalog.pg_trigger AS t
        JOIN pg_catalog.pg_class AS c ON c.oid=t.tgrelid
        JOIN pg_catalog.pg_namespace AS n ON n.oid=c.relnamespace
        JOIN pg_catalog.pg_proc AS p ON p.oid=t.tgfoid
        JOIN pg_catalog.pg_namespace AS pn ON pn.oid=p.pronamespace
        LEFT JOIN pg_catalog.pg_constraint AS k ON k.oid=t.tgconstraint
        LEFT JOIN pg_catalog.pg_namespace AS kn ON kn.oid=k.connamespace
        LEFT JOIN pg_catalog.pg_class AS kc ON kc.oid=k.conrelid
        LEFT JOIN pg_catalog.pg_class AS fc ON fc.oid=k.confrelid
        LEFT JOIN pg_catalog.pg_namespace AS fn ON fn.oid=fc.relnamespace
        LEFT JOIN pg_catalog.pg_class AS rc ON rc.oid=t.tgconstrrelid
        LEFT JOIN pg_catalog.pg_namespace AS rn ON rn.oid=rc.relnamespace
        LEFT JOIN pg_catalog.pg_class AS ix ON ix.oid=t.tgconstrindid
        LEFT JOIN pg_catalog.pg_namespace AS ixn ON ixn.oid=ix.relnamespace
        LEFT JOIN pg_catalog.pg_trigger AS pt ON pt.oid=t.tgparentid
        LEFT JOIN pg_catalog.pg_class AS ptc ON ptc.oid=pt.tgrelid
        LEFT JOIN pg_catalog.pg_namespace AS ptn ON ptn.oid=ptc.relnamespace
        LEFT JOIN pg_catalog.pg_constraint AS ptk ON ptk.oid=pt.tgconstraint
        LEFT JOIN pg_catalog.pg_proc AS ptp ON ptp.oid=pt.tgfoid
        LEFT JOIN pg_catalog.pg_namespace AS ptpn ON ptpn.oid=ptp.pronamespace
        WHERE ({_SCOPE}) AND t.tgisinternal
    """,
    "views": f"""
        SELECT n.nspname,c.relname,c.relkind,
               pg_catalog.pg_get_viewdef(c.oid,false),c.relispopulated
        FROM pg_catalog.pg_class AS c
        JOIN pg_catalog.pg_namespace AS n ON n.oid=c.relnamespace
        WHERE ({_SCOPE}) AND c.relkind IN ('v','m')
    """,
    "rules": f"""
        SELECT n.nspname,c.relname,r.rulename,r.ev_enabled,
               pg_catalog.pg_get_ruledef(r.oid,false)
        FROM pg_catalog.pg_rewrite AS r
        JOIN pg_catalog.pg_class AS c ON c.oid=r.ev_class
        JOIN pg_catalog.pg_namespace AS n ON n.oid=c.relnamespace
        WHERE {_SCOPE}
    """,
    "sequences": f"""
        SELECT n.nspname,c.relname,s.seqtypid::regtype::text,
               s.seqstart,s.seqincrement,s.seqmax,s.seqmin,s.seqcache,s.seqcycle,
               pn.nspname,pc.relname,a.attname,d.deptype
        FROM pg_catalog.pg_sequence AS s
        JOIN pg_catalog.pg_class AS c ON c.oid=s.seqrelid
        JOIN pg_catalog.pg_namespace AS n ON n.oid=c.relnamespace
        LEFT JOIN pg_catalog.pg_depend AS d
          ON d.classid='pg_catalog.pg_class'::pg_catalog.regclass AND d.objid=c.oid
         AND d.refclassid='pg_catalog.pg_class'::pg_catalog.regclass
         AND d.deptype IN ('a','i')
        LEFT JOIN pg_catalog.pg_class AS pc ON pc.oid=d.refobjid
        LEFT JOIN pg_catalog.pg_namespace AS pn ON pn.oid=pc.relnamespace
        LEFT JOIN pg_catalog.pg_attribute AS a
          ON a.attrelid=pc.oid AND a.attnum=d.refobjsubid
        WHERE {_SCOPE}
    """,
    "inheritance": f"""
        SELECT n.nspname,c.relname,pn.nspname,p.relname,
               i.inhseqno,i.inhdetachpending
        FROM pg_catalog.pg_inherits AS i
        JOIN pg_catalog.pg_class AS c ON c.oid=i.inhrelid
        JOIN pg_catalog.pg_namespace AS n ON n.oid=c.relnamespace
        JOIN pg_catalog.pg_class AS p ON p.oid=i.inhparent
        JOIN pg_catalog.pg_namespace AS pn ON pn.oid=p.relnamespace
        WHERE {_SCOPE}
    """,
    "policies": f"""
        SELECT n.nspname,c.relname,p.polname,p.polcmd,p.polpermissive,
               ARRAY(
                   SELECT CASE WHEN role_oid=0 THEN 'PUBLIC' ELSE r.rolname END
                   FROM pg_catalog.unnest(p.polroles) AS roles(role_oid)
                   LEFT JOIN pg_catalog.pg_roles AS r ON r.oid=role_oid
                   ORDER BY 1
               ),
               pg_catalog.pg_get_expr(p.polqual,p.polrelid,false),
               pg_catalog.pg_get_expr(p.polwithcheck,p.polrelid,false)
        FROM pg_catalog.pg_policy AS p
        JOIN pg_catalog.pg_class AS c ON c.oid=p.polrelid
        JOIN pg_catalog.pg_namespace AS n ON n.oid=c.relnamespace
        WHERE {_SCOPE}
    """,
    "extensions": """
        SELECT e.extname,e.extversion,n.nspname,e.extrelocatable,
               ARRAY(
                   SELECT format('%I.%I',cn.nspname,c.relname)
                   FROM pg_catalog.unnest(e.extconfig)
                        WITH ORDINALITY AS x(oid,pos)
                   JOIN pg_catalog.pg_class AS c ON c.oid=x.oid
                   JOIN pg_catalog.pg_namespace AS cn ON cn.oid=c.relnamespace
                   ORDER BY x.pos
               ),
               e.extcondition
        FROM pg_catalog.pg_extension AS e
        JOIN pg_catalog.pg_namespace AS n ON n.oid=e.extnamespace
    """,
    # OID identity columns from _CONSTRAINTS are intentionally omitted. Keep
    # the original catalog projection order and both raw, pretty=false deparses.
    "constraints": f"""
        SELECT n.nspname,c.relname,k.conname,k.contype,
               k.convalidated,k.condeferrable,k.condeferred,k.connoinherit,
               k.conislocal,k.coninhcount,tn.nspname,ty.typname,
               pn.nspname,pc.relname,pk.conname,
               pg_catalog.pg_get_constraintdef(k.oid,false),
               pg_catalog.pg_get_expr(k.conbin,k.conrelid,false)
        FROM pg_catalog.pg_constraint AS k
        JOIN pg_catalog.pg_namespace AS n ON n.oid=k.connamespace
        LEFT JOIN pg_catalog.pg_class AS c ON c.oid=k.conrelid
        LEFT JOIN pg_catalog.pg_type AS ty ON ty.oid=k.contypid
        LEFT JOIN pg_catalog.pg_namespace AS tn ON tn.oid=ty.typnamespace
        LEFT JOIN pg_catalog.pg_constraint AS pk ON pk.oid=k.conparentid
        LEFT JOIN pg_catalog.pg_class AS pc ON pc.oid=pk.conrelid
        LEFT JOIN pg_catalog.pg_namespace AS pn ON pn.oid=pc.relnamespace
        WHERE {_SCOPE}
    """,
    "types": f"""
        SELECT n.nspname,t.typname,t.typtype,t.typcategory,t.typisdefined,
               CASE WHEN t.typrelid=0 THEN NULL ELSE
                   pg_catalog.jsonb_build_array(rel_ns.nspname,rel.relname)
               END,
               CASE WHEN t.typelem=0 THEN NULL ELSE
                   pg_catalog.jsonb_build_array(elem_ns.nspname,elem.typname)
               END,
               CASE WHEN t.typbasetype=0 THEN NULL ELSE
                   pg_catalog.jsonb_build_array(base_ns.nspname,base.typname)
               END,
               t.typtypmod,t.typnotnull,
               pg_catalog.pg_get_expr(t.typdefaultbin,0,false),
               CASE WHEN t.typcollation=0 THEN NULL ELSE
                   pg_catalog.jsonb_build_array(coll_ns.nspname,coll.collname)
               END,
               t.typlen,t.typbyval,t.typalign,t.typstorage,
               CASE WHEN r.rngsubtype IS NULL THEN NULL ELSE
                   pg_catalog.jsonb_build_array(sub_ns.nspname,sub_type.typname)
               END,
               CASE WHEN r.rngsubopc IS NULL THEN NULL ELSE
                   pg_catalog.jsonb_build_array(
                       opc_ns.nspname,opc.opcname,'pg_catalog',am.amname
                   )
               END,
               CASE WHEN r.rngcollation=0 OR r.rngcollation IS NULL THEN NULL ELSE
                   pg_catalog.jsonb_build_array(range_coll_ns.nspname,range_coll.collname)
               END,
               {_function_reference("r.rngcanonical")},
               {_function_reference("r.rngsubdiff")},
               CASE WHEN r.rngmultitypid IS NULL OR r.rngmultitypid=0 THEN NULL ELSE
                   pg_catalog.jsonb_build_array(multi_ns.nspname,multi.typname)
               END
        FROM pg_catalog.pg_type AS t
        JOIN pg_catalog.pg_namespace AS n ON n.oid=t.typnamespace
        LEFT JOIN pg_catalog.pg_class AS rel ON rel.oid=t.typrelid
        LEFT JOIN pg_catalog.pg_namespace AS rel_ns ON rel_ns.oid=rel.relnamespace
        LEFT JOIN pg_catalog.pg_type AS elem ON elem.oid=t.typelem
        LEFT JOIN pg_catalog.pg_namespace AS elem_ns ON elem_ns.oid=elem.typnamespace
        LEFT JOIN pg_catalog.pg_type AS base ON base.oid=t.typbasetype
        LEFT JOIN pg_catalog.pg_namespace AS base_ns ON base_ns.oid=base.typnamespace
        LEFT JOIN pg_catalog.pg_collation AS coll ON coll.oid=t.typcollation
        LEFT JOIN pg_catalog.pg_namespace AS coll_ns ON coll_ns.oid=coll.collnamespace
        LEFT JOIN pg_catalog.pg_range AS r ON r.rngtypid=t.oid
        LEFT JOIN pg_catalog.pg_type AS sub_type ON sub_type.oid=r.rngsubtype
        LEFT JOIN pg_catalog.pg_namespace AS sub_ns ON sub_ns.oid=sub_type.typnamespace
        LEFT JOIN pg_catalog.pg_opclass AS opc ON opc.oid=r.rngsubopc
        LEFT JOIN pg_catalog.pg_namespace AS opc_ns ON opc_ns.oid=opc.opcnamespace
        LEFT JOIN pg_catalog.pg_am AS am ON am.oid=opc.opcmethod
        LEFT JOIN pg_catalog.pg_collation AS range_coll
          ON range_coll.oid=r.rngcollation
        LEFT JOIN pg_catalog.pg_namespace AS range_coll_ns
          ON range_coll_ns.oid=range_coll.collnamespace
        LEFT JOIN pg_catalog.pg_type AS multi ON multi.oid=r.rngmultitypid
        LEFT JOIN pg_catalog.pg_namespace AS multi_ns
          ON multi_ns.oid=multi.typnamespace
        WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
    """,
    "type_labels": """
        SELECT n.nspname,t.typname,e.enumlabel,e.enumsortorder::pg_catalog.text
        FROM pg_catalog.pg_enum AS e
        JOIN pg_catalog.pg_type AS t ON t.oid=e.enumtypid
        JOIN pg_catalog.pg_namespace AS n ON n.oid=t.typnamespace
        WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
    """,
}


def _json_value(value: Any) -> Any:
    """Validate/normalize driver values to the deliberately small JSON domain."""
    if value is None or isinstance(value, (str, bool)):
        return value
    if type(value) is int:
        return value
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    raise TypeError(f"unsupported_catalog_json_value:{type(value).__name__}")


def _reject_json_number(_: str) -> Any:
    raise ValueError("catalog_non_integer_number")


def _canonical_row(row: Sequence[Any]) -> tuple[bytes, list[Any]]:
    values = [_json_value(value) for value in row]
    encoded = json.dumps(
        values,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return encoded, values


def _canonical_constraint_rows(rows: list[Any]) -> list[Any]:
    """Normalize CHECK AND grouping and sort rows for semantic comparison."""
    normalized = []
    for row in rows:
        if type(row) is not list or len(row) != 17:
            raise ValueError("migration_catalog_constraint_invalid")
        value = list(row)
        if value[3] == "c":
            expression = value[16]
            try:
                canonical = canonical_check_expression(expression)
            except ValueError:
                raise ValueError("migration_catalog_constraint_invalid") from None
            value[15] = ["CHECK", canonical]
            value[16] = canonical
        normalized.append(value)
    return sorted(normalized, key=lambda row: _canonical_row(row)[0])


def _select_rows(cursor: Any, query: str) -> list[Sequence[Any]]:
    """Execute one catalog SELECT; fail closed if a future edit adds a write."""
    if not query.lstrip().upper().startswith("SELECT") or ";" in query:
        raise RuntimeError("migration_catalog_only_single_select_allowed")
    cursor.execute(query)
    return cursor.fetchall()


def _select_catalog_section(
    conn: Any, name: str, query: str, projection_bytes: int
) -> tuple[list[tuple[bytes, list[Any]]], int]:
    if not query.lstrip().upper().startswith("SELECT") or ";" in query:
        raise RuntimeError("migration_catalog_only_single_select_allowed")
    probe = f"SELECT * FROM ({query.rstrip()}) AS vka_catalog_probe LIMIT 0"
    with conn.cursor() as cursor:
        cursor.execute(probe)
        description = cursor.description
    if not description or len(description) > 256:
        raise RuntimeError("migration_catalog_row_invalid")
    aliases = [f"c{index}" for index in range(len(description))]
    columns = ",".join(f'q."{column}"' for column in aliases)
    alias_list = ",".join(f'"{column}"' for column in aliases)
    row_json = f"pg_catalog.jsonb_build_array({columns})::text"
    statement = (
        "SELECT CASE WHEN pg_catalog.octet_length(" + row_json + f") <= {_MAX_ROW_BYTES} "
        f"THEN {row_json} ELSE NULL END, "
        "pg_catalog.octet_length(" + row_json + ") "
        f"FROM ({query.rstrip()}) AS q ({alias_list}) LIMIT {_MAX_SECTION_ROWS + 1}"
    )
    if not statement.lstrip().upper().startswith("SELECT") or ";" in statement:
        raise RuntimeError("migration_catalog_only_single_select_allowed")

    canonical_rows = []
    with conn.cursor(name="migration_catalog_" + name) as cursor:
        cursor.itersize = 1
        cursor.execute(statement)
        for row in cursor:
            if len(canonical_rows) == _MAX_SECTION_ROWS:
                raise RuntimeError("migration_catalog_row_limit")
            if len(row) != 2 or type(row[1]) is not int:
                raise RuntimeError("migration_catalog_row_invalid")
            if row[1] > _MAX_ROW_BYTES or row[0] is None:
                raise RuntimeError("migration_catalog_row_limit")
            if type(row[0]) is not str or len(row[0].encode("utf-8")) != row[1]:
                raise RuntimeError("migration_catalog_row_invalid")
            try:
                values = json.loads(
                    row[0],
                    parse_float=_reject_json_number,
                    parse_constant=_reject_json_number,
                )
            except ValueError:
                raise RuntimeError("migration_catalog_row_invalid") from None
            if type(values) is not list:
                raise RuntimeError("migration_catalog_row_invalid")
            encoded, values = _canonical_row(values)
            projection_bytes += len(encoded)
            if projection_bytes > _MAX_PROJECTION_BYTES:
                raise RuntimeError("migration_catalog_projection_limit")
            canonical_rows.append((encoded, values))
    return canonical_rows, projection_bytes


def _validate_migration_snapshot_cursor(cursor: Any) -> None:
    settings = _select_rows(
        cursor,
        """
        SELECT pg_catalog.current_setting('server_version_num')::integer,
               pg_catalog.current_setting('transaction_isolation'),
               pg_catalog.current_setting('transaction_read_only'),
               pg_catalog.current_setting('search_path', true),
               pg_catalog.current_setting('timezone', true),
               pg_catalog.current_setting('datestyle', true),
               pg_catalog.current_setting('intervalstyle', true),
               pg_catalog.current_setting('row_security', true),
               pg_catalog.current_setting('bytea_output', true),
               pg_catalog.current_setting('extra_float_digits', true),
               pg_catalog.current_setting('quote_all_identifiers', true),
               pg_catalog.current_setting('lc_monetary', true),
               pg_catalog.current_setting('standard_conforming_strings', true),
               pg_catalog.current_setting('server_encoding', true),
               pg_catalog.current_setting('client_encoding', true)
        """,
    )
    if len(settings) != 1 or len(settings[0]) != 15:
        raise RuntimeError("migration_catalog_unexpected_session_settings")
    (
        server_version,
        isolation,
        read_only,
        search_path,
        timezone,
        datestyle,
        intervalstyle,
        row_security,
        bytea_output,
        extra_float_digits,
        quote_all_identifiers,
        lc_monetary,
        standard_conforming_strings,
        server_encoding,
        client_encoding,
    ) = settings[0]
    if int(server_version) // 10000 != 17:
        raise RuntimeError("migration_catalog_requires_pg17")
    if isolation not in {"repeatable read", "serializable"} or read_only != "on":
        raise RuntimeError("migration_catalog_requires_read_only_repeatable_read")
    if search_path != "pg_catalog":
        raise RuntimeError("migration_catalog_requires_pg_catalog_search_path")
    if (
        timezone,
        datestyle,
        intervalstyle,
        row_security,
        bytea_output,
        extra_float_digits,
        quote_all_identifiers,
        lc_monetary,
        standard_conforming_strings,
        server_encoding,
        client_encoding,
    ) != ("UTC", "ISO, YMD", "postgres", "off", "hex", "3", "off", "C", "on", "UTF8", "UTF8"):
        raise RuntimeError("migration_catalog_requires_canonical_session_gucs")


def require_migration_snapshot_transaction(conn: Any) -> None:
    """Require the fixed read-only PostgreSQL 17 snapshot contract.

    This check is shared with the data inventory reader so it can reject an
    unsafe connection before issuing any project-table query.
    """
    if getattr(conn, "autocommit", False):
        raise RuntimeError("migration_catalog_requires_caller_transaction")

    with conn.cursor() as cursor:
        _validate_migration_snapshot_cursor(cursor)


def require_migration_database_admission_closed(conn: Any) -> None:
    """Check the MVCC view and a fresh maintenance-session view of login state."""
    if getattr(conn, "autocommit", False):
        raise RuntimeError("migration_catalog_requires_caller_transaction")
    try:
        info = conn.info
        database_name = info.dbname
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT d.datallowconn FROM pg_catalog.pg_database AS d "
                "WHERE d.datname=pg_catalog.current_database()"
            )
            rows = cursor.fetchall()
    except Exception:
        raise RuntimeError("migration_catalog_database_admission_unavailable") from None
    if (
        type(rows) not in {list, tuple}
        or len(rows) != 1
        or type(rows[0]) not in {list, tuple}
        or len(rows[0]) != 1
        or type(rows[0][0]) is not bool
        or rows[0][0]
    ):
        raise RuntimeError("migration_catalog_database_admission_open")
    if type(database_name) is not str or not database_name:
        raise RuntimeError("migration_catalog_database_admission_unavailable")
    try:
        live_value = _probe_database_admission(conn, database_name)
    except Exception:
        raise RuntimeError("migration_catalog_database_admission_unavailable") from None
    if live_value is not False:
        raise RuntimeError("migration_catalog_database_admission_open")


def _probe_database_admission(conn: Any, database_name: str) -> bool:
    """Read ALLOW_CONNECTIONS through template1, outside the caller's snapshot."""
    info = conn.info
    host, port, user = info.host, info.port, info.user
    if type(host) is not str or not host.startswith("/") or type(user) is not str or not user:
        raise ValueError("migration_catalog_database_admission_unavailable")
    dsn = make_conninfo(
        host=host,
        port=port,
        user=user,
        dbname="template1",
        passfile="/dev/null",
        connect_timeout=3,
    )
    with psycopg.connect(
        dsn,
        autocommit=True,
        options="-c search_path=pg_catalog -c statement_timeout=3000 -c lock_timeout=3000",
    ) as maintenance:
        rows = maintenance.execute(
            "SELECT datallowconn FROM pg_catalog.pg_database WHERE datname=%s",
            (database_name,),
        ).fetchall()
    if (
        type(rows) not in {list, tuple}
        or len(rows) != 1
        or type(rows[0]) not in {list, tuple}
        or len(rows[0]) != 1
        or type(rows[0][0]) is not bool
    ):
        raise ValueError("migration_catalog_database_admission_unavailable")
    return rows[0][0]


def migration_catalog_objects(conn: Any) -> dict[str, Any]:
    """Return every in-scope catalog row in a deterministic JSON projection.

    The caller must configure ``search_path=pg_catalog`` before entering a
    read-only REPEATABLE READ or SERIALIZABLE transaction. This function
    deliberately does not start, commit, roll back, or change session settings.
    """
    if getattr(conn, "autocommit", False):
        raise RuntimeError("migration_catalog_requires_caller_transaction")

    with conn.cursor() as cursor:
        _validate_migration_snapshot_cursor(cursor)

    sections: dict[str, list[list[Any]]] = {}
    projection_bytes = 0
    for name in _SECTIONS:
        canonical_rows, projection_bytes = _select_catalog_section(
            conn, name, _QUERIES[name], projection_bytes
        )
        canonical_rows.sort(key=lambda item: item[0])
        sections[name] = [values for _, values in canonical_rows]

    return {
        "format": 1,
        "postgres_major": 17,
        "owner_acl_included": False,
        "sections": sections,
    }
