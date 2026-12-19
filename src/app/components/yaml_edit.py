"""Write edited configuration data back into the YAML text it was read from.

``edit_yaml(text, data)`` returns ``text`` with the fewest changes that make it load as ``data``:
entries whose value did not change keep their bytes, including comments, quoting, number format and
blank lines. Unchanged data returns the text itself.

Anchors stay where they can: editing an entry that uses ``*name`` or ``<<: *name`` affects only that
entry, and editing the anchored entry itself writes the old values out where they were shared.

The result is always checked by loading it. Text this module cannot edit in place is written out in
full, keeping only the leading comment block, so the saved values are right in every case.
"""
from __future__ import annotations

import difflib
import re
from typing import Any

import yaml

_WIDE = 1 << 30
_MERGE = object()  # stands for a mapping's "<<" entry


_Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)  # the same values, loaded faster


class _Unsupported(Exception):
    """This text cannot be edited in place."""


class _Dumper(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True


def _represent_text(dumper, value):
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style="|" if "\n" in value else None)


_Dumper.add_representer(str, _represent_text)


def same_data(left: Any, right: Any) -> bool:
    """Equality that tells ``0``, ``0.0`` and ``False`` apart and compares mapping order."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return list(left) == list(right) and all(same_data(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(map(same_data, left, right))
    return left == right or (left != left and right != right)


def load_yaml(text: str) -> Any:
    """Load YAML so that entries sharing an anchor are separate values, safe to edit one at a time."""
    def separate(value):
        if isinstance(value, dict):
            return {key: separate(child) for key, child in value.items()}
        return [separate(child) for child in value] if isinstance(value, list) else value
    return separate(yaml.load(text, _Loader))


def leading_comments(text: str) -> str:
    """The comment block a file opens with, such as Hydra's ``# @package _global_`` directive."""
    kept = []
    for line in text.splitlines(keepends=True):
        if line.strip() and not line.lstrip().startswith("#"):
            break
        kept.append(line)
    return "".join(kept)


def dump_yaml(data: Any) -> str:
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=_WIDE)


def edit_yaml(text: str, data: dict) -> str:
    try:
        before = yaml.load(text, _Loader)
    except yaml.YAMLError:
        before = None
    if same_data({} if before is None else before, data):
        return text
    if isinstance(before, dict) and before and data:
        try:
            result = _Editor(text).document(before, data)
            if same_data(yaml.load(result, _Loader), data):
                return result
        except (_Unsupported, yaml.YAMLError):
            pass
    header = leading_comments(text)
    if header and not header.endswith("\n"):
        header += "\n"
    return header + dump_yaml(data)


def _scalar(value, style=None) -> str:
    if isinstance(value, str) and "\n" in value:
        style = '"'
    elif not isinstance(value, str) or style not in ("'", '"'):
        style = None
    rendered = yaml.dump(value, Dumper=yaml.SafeDumper, default_style=style, default_flow_style=True,
                         sort_keys=False, allow_unicode=True, width=_WIDE)
    return rendered.removesuffix("\n").removesuffix("\n...")


def _indented(block: str, column: int) -> str:
    return "".join(" " * column + line if line.strip() else line for line in block.splitlines(keepends=True))


def _is_block(node) -> bool:
    return isinstance(node, yaml.CollectionNode) and not node.flow_style and bool(node.value)


def _attached(gap: str) -> int:
    """Where the comments directly above an entry start in the text between it and the previous one.

    Anything before the last blank line belongs to the file, not to the entry."""
    position = attached = 0
    for line in gap.splitlines(keepends=True):
        position += len(line)
        if not line.strip() and line.endswith("\n"):
            attached = position
    return attached


class _Alias(yaml.ScalarNode):
    """Where ``*name`` is written; composing puts the anchored node there instead."""

    def __init__(self, event):
        super().__init__("alias", event.anchor, event.start_mark, event.end_mark)
        self.name = event.anchor


class _Editor:
    def __init__(self, text: str):
        self.text = text
        self.anchors, self.aliases = [], []  # in file order
        for event in yaml.parse(text, Loader=yaml.SafeLoader):
            if isinstance(event, yaml.AliasEvent):
                self.aliases.append(_Alias(event))
            elif getattr(event, "anchor", None):
                self.anchors.append((event.start_mark.index, event.anchor))
        self.expand: set[str] = set()  # anchors whose value changed: their uses are written out
        self.changed: set[str] = set()

    def document(self, old: dict, new: dict) -> str:
        root = yaml.compose(self.text, Loader=yaml.SafeLoader)
        if not (_is_block(root) and isinstance(root, yaml.MappingNode)):
            raise _Unsupported
        while True:
            start, end, body = self.mapping(root, old, new)
            if self.changed <= self.expand:
                return self.text[:start] + body + self.text[end:]
            self.expand |= self.changed

    # Anchors

    def written(self, node, after: int):
        """The node as written at its place after ``after``: itself, or the alias that repeats it."""
        if node.start_mark.index >= after:
            return node
        return next(alias for alias in self.aliases if alias.start_mark.index >= after)

    def replaces(self, start: int, end: int):
        """Text from ``start`` to ``end`` goes, with any anchors defined in it."""
        self.changed.update(name for index, name in self.anchors if start <= index < end)

    def shares_changed(self, start: int, end: int) -> bool:
        return any(alias.name in self.expand and start <= alias.start_mark.index < end for alias in self.aliases)

    @staticmethod
    def construct(node):
        return yaml.constructor.SafeConstructor().construct_document(node)

    # Positions

    def line_start(self, index: int) -> int:
        return self.text.rfind("\n", 0, index) + 1

    def items(self, node) -> list:
        """A block sequence's items as written."""
        found, after = [], node.start_mark.index
        for item in node.value:
            found.append(self.written(item, after))
            after = self.content_end(found[-1])
        return found

    def content_end(self, node) -> int:
        if _is_block(node):
            last = node.value[-1]
            if isinstance(last, tuple):
                return self.content_end(self.written(last[1], last[0].end_mark.index))
            return self.content_end(self.items(node)[-1])
        return node.end_mark.index

    def entry_end(self, node) -> int:
        """Just past the last line of a value, with its trailing comment."""
        end = self.content_end(node)
        if self.text[end - 1:end] == "\n":
            return end  # a "|" or ">" text already ends at the start of the next line
        newline = self.text.find("\n", end)
        return len(self.text) if newline < 0 else newline + 1

    # Values

    def value(self, node, old, new, start: int, whole) -> str:
        """Text from ``start`` to the end of the entry, with ``node``'s value replaced.

        ``whole()`` writes the entry out again when its old layout cannot hold the new value."""
        end = self.entry_end(node)
        if same_data(old, new) and not self.shares_changed(start, end):
            return self.text[start:end]
        anchor = re.match(r"&(\S+)\s*", self.text[node.start_mark.index:end])
        if anchor and not same_data(old, new):
            self.changed.add(anchor[1])
        if _is_block(node) and type(old) is type(new) and new:
            edit = self.mapping if isinstance(node, yaml.MappingNode) else self.sequence
            first, last, body = edit(node, old, new)
            return self.text[start:first] + body + self.text[last:end]
        inline = not _is_block(node) and not (isinstance(node, yaml.ScalarNode) and node.style in ("|", ">"))
        collection = isinstance(new, (dict, list))
        if inline and (not collection or not new or isinstance(node, yaml.CollectionNode) and node.value):
            first, last = node.start_mark.index + (anchor.end() if anchor else 0), node.end_mark.index
            rendered = _scalar(new, getattr(node, "style", None))
            if first == last and not self.text[:first].endswith((" ", "\n")):
                rendered = " " + rendered  # an empty value, as in "key:"
            return self.text[start:first] + rendered + self.text[last:end]
        self.replaces(start, end)
        return whole()

    # Collections. A collection is rebuilt from one chunk of text per entry; a chunk is the gap
    # above the entry (blank lines and comments) and the entry's own lines.

    def mapping(self, node, old: dict, new: dict):
        head = node.value[0][0].start_mark  # the collection's own mark may be an anchor on the parent's line
        column = head.column
        entries, merged = [], {}
        for key_node, value_node in node.value:
            value_node = self.written(value_node, key_node.end_mark.index)
            if key_node.tag == "tag:yaml.org,2002:merge":
                if merged or not isinstance(value_node, _Alias):
                    raise _Unsupported
                merge = value_node.name
                merged = self.construct(next(value for key, value in node.value if key is key_node))
                entries.append((_MERGE, key_node, value_node))
            else:
                entries.append((self.construct(key_node), key_node, value_node))
        own = [key for key, *_ in entries if key is not _MERGE]
        if [*merged, *(key for key in own if key not in merged)] != list(old) or len(set(own)) != len(own):
            raise _Unsupported  # duplicate keys
        order = list(new)
        keep_merge = bool(merged) and merge not in self.expand and all(key in new for key in merged)
        if keep_merge:
            order = [key for key in new if key in own or key not in merged or not same_data(new[key], merged[key])]
            following = own[next(i for i, entry in enumerate(entries) if entry[0] is _MERGE):]
            order.insert(next((i for i, key in enumerate(order) if key in following), len(order)), _MERGE)

        renamed = self.renames(old, new)
        begin = self.line_start(head.index)
        inline_start = bool(self.text[begin:head.index].strip())  # "- key: value"
        if inline_start:
            begin = head.index

        chunks, position = {}, begin
        for key, key_node, value_node in entries:
            first = key_node.start_mark.index
            lead = first if inline_start and first == begin else self.line_start(first)
            if self.text[lead:first].strip() or lead < position:
                raise _Unsupported
            target = renamed.get(key, key)
            if key is _MERGE:
                end = self.entry_end(value_node)
                chunks[key] = (self.text[position:lead], self.text[first:end] if keep_merge else None)
            elif target in new:
                def whole(k=target):
                    return _indented(dump_yaml({k: new[k]}), column)[column:]

                if target == key:
                    body = self.value(value_node, old[key], new[target], first, whole)
                else:
                    body = _scalar(target, key_node.style) + self.value(
                        value_node, old[key], new[target], key_node.end_mark.index, whole)
                chunks[target] = (self.text[position:lead], body)
            else:
                self.replaces(first, self.entry_end(value_node))
                chunks[key] = (self.text[position:lead], None)
            position = self.entry_end(value_node)
        rebuilt = self.assemble(chunks, order,
                                lambda key: _indented(dump_yaml({key: new[key]}), column)[column:], column)
        return begin, position, rebuilt[column:] if inline_start else rebuilt

    @staticmethod
    def renames(old: dict, new: dict) -> dict:
        """Entries whose key changed and whose nonempty mapping did not, such as a renamed method."""
        added = [key for key in new if key not in old]
        result = {}
        for key in old:
            if key not in new and isinstance(old[key], dict) and old[key]:
                match = next((name for name in added if same_data(new[name], old[key])), None)
                if match is not None:
                    added.remove(match)
                    result[key] = match
        return result

    def sequence(self, node, old: list, new: list):
        begin = self.line_start(self.items(node)[0].start_mark.index)
        column = len(self.text[begin:]) - len(self.text[begin:].lstrip(" "))
        # Pair old items with new ones; unpaired old items go, unpaired new ones are written.
        source = {}
        matcher = difflib.SequenceMatcher(None, [dump_yaml(item) for item in old],
                                          [dump_yaml(item) for item in new], autojunk=False)
        for tag, a1, a2, b1, b2 in matcher.get_opcodes():
            if tag == "equal" or tag == "replace" and a2 - a1 == b2 - b1:
                source.update(zip(range(a1, a2), range(b1, b2)))

        def whole(index):
            return _indented(dump_yaml([new[index]]), column)[column:]

        chunks, position = {}, begin
        for index, item in enumerate(self.items(node)):
            lead = self.line_start(item.start_mark.index)
            first = lead + column
            if lead < position or self.text[lead:first].strip() or self.text[first:first + 1] != "-":
                raise _Unsupported
            gap = self.text[position:lead]
            if index in source:
                target = source[index]
                chunks[target] = (gap, self.value(item, old[index], new[target], first, lambda t=target: whole(t)))
            else:
                self.replaces(first, self.entry_end(item))
                chunks["removed", index] = (gap, None)
            position = self.entry_end(item)
        return begin, position, self.assemble(chunks, list(range(len(new))), whole, column)

    @staticmethod
    def assemble(chunks: dict, order: list, write, column: int) -> str:
        """Join chunks in ``order``, writing entries without one. ``chunks`` maps an entry to
        ``(gap, body)`` in file order; a ``None`` body is an entry that was removed."""
        kept_gaps, carried = {}, ""
        for key, (gap, body) in chunks.items():
            if body is None:
                carried += gap[:_attached(gap)]  # the entry's own comment goes with it
            else:
                kept_gaps[key] = carried + gap
                carried = ""
        result = ""
        for key in order:
            body = chunks[key][1] if key in kept_gaps else write(key)
            if result and not result.endswith("\n"):
                result += "\n"
            result += kept_gaps.get(key, "") + " " * column + body
        return result + carried
