"""Find the destructive or irreversible risk in a migration, for disclosure.

Allow-list only: a statement is low risk if it adds something the previous code
can ignore, so it can stay in place when code is rolled back. Everything else,
including anything not understood, is disclosed as a risk the approval must accept.
"""

import re

NAME = r"(?:`[^`]+`|[A-Za-z_][A-Za-z0-9_$]*)(?:\.(?:`[^`]+`|[A-Za-z_][A-Za-z0-9_$]*))?"


def _clean(sql):
    """Remove comments and blank out string literals; None if not safely parseable."""
    out, i = [], 0
    while i < len(sql):
        two, char = sql[i:i + 2], sql[i]
        if two == "/*":
            end = sql.find("*/", i + 2)
            if end < 0 or sql[i + 2:i + 3] in ("!", "+"):  # executable comment
                return None
            i, char = end + 2, " "
        elif char == "#" or (two == "--" and (i + 2 >= len(sql) or sql[i + 2] in " \t\r\n")):
            end = sql.find("\n", i)
            i, char = (len(sql) if end < 0 else end), " "
        elif char in "'\"":
            j = i + 1
            while j < len(sql):
                if sql[j] == "\\":
                    j += 2
                elif sql[j] == char and sql[j + 1:j + 2] == char:
                    j += 2
                elif sql[j] == char:
                    break
                else:
                    j += 1
            if j >= len(sql):
                return None
            i, char = j + 1, "'s'"
        elif char == "`":
            end = sql.find("`", i + 1)
            if end < 0:
                return None
            i, char = end + 1, sql[i:end + 1]
        else:
            i += 1
        out.append(char)
    return "".join(out)


def _split(text, separator):
    parts, depth, current = [], 0, []
    for char in text:
        depth += (char == "(") - (char == ")")
        if char == separator and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    parts.append("".join(current).strip())
    return [p for p in parts if p]


def _added_column_is_safe(definition):
    """Old code inserts without this column, so it must be optional."""
    if re.search(r"(?i)\b(UNIQUE|PRIMARY|REFERENCES|CHECK|AUTO_INCREMENT|GENERATED|AS)\b", definition):
        return False
    return not re.search(r"(?i)\bNOT\s+NULL\b", definition) or bool(re.search(r"(?i)\bDEFAULT\b", definition))


def _alter_clause_is_safe(clause):
    if re.match(r"(?is)^ADD\s+(INDEX|KEY)\b[^()]*\([^;]*\)$", clause):
        return True
    column = re.match(r"(?is)^ADD\s+(?:COLUMN\s+)?(%s)\s+(.+)$" % NAME, clause)
    if not column:
        return False
    if column.group(1).upper() in ("CONSTRAINT", "UNIQUE", "PRIMARY", "FOREIGN", "FULLTEXT",
                                   "SPATIAL", "INDEX", "KEY", "CHECK", "PARTITION"):
        return False
    return _added_column_is_safe(column.group(2))


def _statement_is_safe(statement):
    if re.match(r"(?is)^CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+%s\s*\(" % NAME, statement):
        # A new table is unused by the old code; refuse copies and cross-table effects.
        return not re.search(r"(?i)\b(SELECT|REFERENCES|LIKE|UNION)\b", statement)
    if re.match(r"(?is)^CREATE\s+INDEX\s+%s\s+ON\s+%s\s*\(" % (NAME, NAME), statement):
        return True
    alter = re.match(r"(?is)^ALTER\s+TABLE\s+%s\s+(.+)$" % NAME, statement)
    if alter:
        clauses = _split(alter.group(1), ",")
        return bool(clauses) and all(_alter_clause_is_safe(c) for c in clauses)
    return False


def unsafe_statements(sql):
    """Return the statements to disclose as risky; an empty list means additive only."""
    cleaned = _clean(sql)
    if cleaned is None:
        return ["unparseable or executable comment"]
    statements = _split(cleaned, ";")
    if not statements:
        return ["no statements"]
    return [" ".join(s.split())[:80] for s in statements if not _statement_is_safe(s)]
