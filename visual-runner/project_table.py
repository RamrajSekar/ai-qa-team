"""Read bounded native and accessible tables through WebDriver."""
from time import monotonic
from urllib.parse import quote


MAX_ROWS = 50
MAX_COLUMNS = 30
MAX_TABLES = 12
TABLE = "self::table or @role='table' or @role='grid'"
HEADER = "self::th[not(@scope='row')] or @role='columnheader'"
CELL = "self::td or self::th or @role='cell' or @role='gridcell' or @role='columnheader' or @role='rowheader'"
ROW = "self::tr or @role='row'"
ELEMENT_KEY = "element-6066-11e4-a52e-4f735466cecf"


class TableUnavailable(Exception):
    pass


def observe_table(command, rule):
    deadline = monotonic() + 4

    def call(method, path, payload=None):
        if monotonic() >= deadline:
            raise TableUnavailable
        return command(method, path, payload)

    def elements(path, selector, limit):
        records = call("POST", path, {"using": "xpath", "value": selector})
        if len(records) > limit:
            raise TableUnavailable
        return ["element/" + quote(item[ELEMENT_KEY], safe="") for item in records]

    def visible(path):
        return call("GET", f"{path}/displayed")

    def cell_text(path):
        return call("GET", f"{path}/text").strip()

    try:
        tables = [path for path in elements("elements", f"//*[{TABLE}]", MAX_TABLES)
                  if visible(path) and (rule.get("target") is None
                                        or call("GET", f"{path}/computedlabel").strip() == rule["target"])]
        if len(tables) != 1:
            return None
        table = tables[0]
        if (call("GET", f"{table}/attribute/aria-busy") == "true"
                or elements(f"{table}/elements", f".//*[{TABLE} or @aria-busy='true']", 1)):
            return None
        rows = [path for path in elements(f"{table}/elements", f".//*[{ROW}]", MAX_ROWS + 1) if visible(path)]
        headers = [path for path in elements(f"{table}/elements", f".//*[{ROW}][*[{HEADER}]]", MAX_ROWS + 1)
                   if path in rows]
        if len(headers) != 1:
            return None
        data_rows = [path for path in rows if path != headers[0]]
        if len(data_rows) > MAX_ROWS:
            return None
        if rule["kind"] == "table_row_count":
            # A placeholder or merged layout does not establish a data row count.
            for row in data_rows:
                if not elements(f"{row}/elements", f"./*[{CELL}]", MAX_COLUMNS):
                    return None
            if elements(f"{table}/elements", ".//*[@colspan > 1 or @aria-colspan > 1]", 1):
                return None
            return len(data_rows) == rule["value"]

        if elements(f"{table}/elements", ".//*[@colspan > 1 or @rowspan > 1 or @rowspan='0' or @aria-colspan > 1 or @aria-rowspan > 1 or @aria-colindex]", 1):
            return None
        head = elements(f"{headers[0]}/elements", f"./*[{CELL}]", MAX_COLUMNS)
        heading_cells = elements(f"{headers[0]}/elements", f"./*[{HEADER}]", MAX_COLUMNS)
        columns = [index for index, cell in enumerate(head)
                   if cell in heading_cells and visible(cell) and cell_text(cell) == rule["column"]]
        if len(columns) != 1:
            return None
        if not data_rows:
            return False
        index = columns[0]
        matches = True
        for row in data_rows:
            cells = elements(f"{row}/elements", f"./*[{CELL}]", MAX_COLUMNS)
            if len(cells) != len(head) or not visible(cells[index]):
                return None
            matches &= cell_text(cells[index]) == rule["value"]
        return matches
    except TableUnavailable:
        return None
