"""Frozen split assignments. Related items stay in one group, and a group in one split."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import re

from ..contracts import ContractError, FieldError, OfferBundle
from .records import Split, SplitItem, SplitManifest

_WORD = re.compile(r'\w+')


def normalized_text(text: str) -> str:
    """Case, punctuation and spacing removed, so a repost with cosmetic edits is the same text."""
    return ' '.join(_WORD.findall(text.casefold()))


class SplitIndex:
    """Lookup for a checked split manifest. Excluded items are known but never scored."""

    def __init__(self, items: Sequence[SplitItem]):
        self.items = {item.item_id: item for item in items}

    def group(self, item_id: str) -> str:
        return self.items[item_id].group_id

    def usable(self, item_id: str, split: Split) -> bool:
        item = self.items[item_id]
        return item.split == split and item.excluded_reason is None


def check_splits(manifest: SplitManifest, texts: Mapping[str, str],
                 offers: Sequence[OfferBundle]) -> SplitIndex:
    """Raise when any item is unassigned or related items cross a split or a group.

    Items are related through their group, property, identical text or a declared link,
    in any chain of those.
    """
    errors: list[FieldError] = []
    items: dict[str, SplitItem] = {}
    for i, item in enumerate(manifest.items):
        if item.item_id in items:
            errors.append(FieldError(f'items[{i}].item_id', 'duplicate_id', f'{item.item_id} is assigned twice'))
        items[item.item_id] = item

    parent: dict[tuple[str, str], tuple[str, str]] = {}

    def find(node: tuple[str, str]) -> tuple[str, str]:
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def join(item_id: str, kind: str, value: str) -> None:
        parent[find(('item', item_id))] = find((kind, value))

    for item in items.values():
        join(item.item_id, 'group', item.group_id)
        if item.property_id is not None:
            join(item.item_id, 'property', item.property_id)
    for i, link in enumerate(manifest.links):
        for name in (link.left_item_id, link.right_item_id):
            if name not in items:
                errors.append(FieldError(f'links[{i}]', 'unknown_reference', f'{name} is not in items'))
        join(link.left_item_id, 'item', link.right_item_id)
    for item_id, text in texts.items():
        join(item_id, 'text', normalized_text(text))
    for bundle in offers:
        if bundle.property is not None:
            join(bundle.offer_id, 'property', bundle.property.property_id)
        for text in bundle.texts:
            join(bundle.offer_id, 'text', normalized_text(text.text))
    for item_id in [*texts, *(bundle.offer_id for bundle in offers)]:
        if item_id not in items:
            errors.append(FieldError('items', 'unassigned_item', f'{item_id} has no split'))

    related: dict[tuple[str, str], list[SplitItem]] = {}
    for item in items.values():
        related.setdefault(find(('item', item.item_id)), []).append(item)
    for members in related.values():
        names = ', '.join(sorted(m.item_id for m in members))
        splits = sorted({m.split.value for m in members})
        groups = sorted({m.group_id for m in members})
        if len(splits) > 1:
            errors.append(FieldError('items', 'split_leakage',
                                     f'related items are in {" and ".join(splits)}: {names}'))
        elif len(groups) > 1:
            errors.append(FieldError('items', 'group_mismatch',
                                     f'related items are in groups {" and ".join(groups)}: {names}'))
    if errors:
        raise ContractError(errors)
    return SplitIndex(manifest.items)
