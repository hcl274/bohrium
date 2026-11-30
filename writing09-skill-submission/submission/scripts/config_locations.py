"""Map JSON configuration facts back to their source lines."""

from bisect import bisect_left
import json
import re


def json_leaf_lines(text):
    """Map flattened paths to the line containing each scalar value.

    The input must already have passed JSON validation. Object nodes keep
    their complete sequence of keys, including array indices, while scanning.
    Rendered paths that collide (for example a literal "a.b" and nested a.b)
    have no unambiguous entry in the public map.
    """
    decoder = json.JSONDecoder()
    whitespace = re.compile(r"[ \t\r\n]*")
    newlines = [match.start() for match in re.finditer("\n", text)]

    def scan(index):
        index = whitespace.match(text, index).end()
        if text[index] == "{":
            children = {}
            index = whitespace.match(text, index + 1).end()
            while text[index] != "}":
                key, index = decoder.raw_decode(text, index)
                index = whitespace.match(text, index).end()
                subtree, index = scan(index + 1)
                children[key] = subtree
                index = whitespace.match(text, index).end()
                if text[index] == ",":
                    index = whitespace.match(text, index + 1).end()
            return children, index + 1

        if text[index] == "[":
            children = []
            index = whitespace.match(text, index + 1).end()
            while text[index] != "]":
                subtree, index = scan(index)
                children.append(subtree)
                index = whitespace.match(text, index).end()
                if text[index] == ",":
                    index = whitespace.match(text, index + 1).end()
            return children, index + 1

        _, end = decoder.raw_decode(text, index)
        return bisect_left(newlines, index) + 1, end

    def leaves(node, path=""):
        if isinstance(node, dict):
            for key, child in node.items():
                yield from leaves(child, f"{path}.{key}" if path else key)
        elif isinstance(node, list):
            for index, child in enumerate(node):
                yield from leaves(child, f"{path}[{index}]")
        else:
            yield path, node

    locations = {}
    ambiguous = set()
    root, _ = scan(0)
    for path, line in leaves(root):
        if path in locations:
            ambiguous.add(path)
        locations[path] = line
    return {path: line for path, line in locations.items() if path not in ambiguous}


def toml_leaf_lines(text):
    """Locate TOML leaves for single-line assignments and ordinary tables.

    If a physical line cannot be parsed on its own, abstain. Multiline
    assignments and arrays of tables still have parsed values, but this
    function does not claim a source line for those files.
    """
    import tomllib

    def leaves(node, path=""):
        if isinstance(node, dict):
            for key, child in node.items():
                yield from leaves(child, f"{path}.{key}" if path else key)
        elif isinstance(node, list):
            for index, child in enumerate(node):
                yield from leaves(child, f"{path}[{index}]")
        else:
            yield path

    locations = {}
    ambiguous = set()
    table = ""
    for line_no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            node = tomllib.loads(line)
        except tomllib.TOMLDecodeError:
            return {}
        if line.startswith("["):
            table_parts = []
            while isinstance(node, dict) and len(node) == 1:
                key, node = next(iter(node.items()))
                table_parts.append(key)
            if node != {}:
                return {}
            table = ".".join(table_parts)
            continue
        for path in leaves(node, table):
            if path in locations:
                ambiguous.add(path)
            locations[path] = line_no
    return {path: line for path, line in locations.items() if path not in ambiguous}
