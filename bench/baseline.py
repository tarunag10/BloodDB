#!/usr/bin/env python3
"""Pure-Python implementation of the same engine algorithm for comparison.

Same data structures as BloodDB: 4096-byte slotted B+tree pages (16-byte header,
8-byte slots, data packed from the end of the page), splits on insert, leaf sibling
chain for range scans, tombstone leaf delete, and the same WAL record layout
([u32 len][u32 crc32][u64 lsn][u8 kind][payload], page images of page_id + 4096 bytes).
CRC32 uses zlib.crc32 (the same IEEE CRC32; C helper so the Python column is not
dominated by a byte-at-a-time Python loop). Transactions buffer writes and apply
them at commit; each commit logs dirty page images.
"""
import json
import struct
from struct import unpack_from, pack_into
import sys
import time
import zlib

PAGE = 4096
HEADER = 16
SLOT = 8
LEAF = 1
INTERNAL = 2
MAX_KEY = 512
MAX_VALUE = 3000
WK_BEGIN, WK_COMMIT, WK_PAGE_IMAGE, WK_ABORT = 1, 2, 3, 4
MASK64 = (1 << 64) - 1


def key_of(i):
    return (i ^ (1 << 63)).to_bytes(8, "big")


def val_of(i):
    return struct.pack("<QQ", i & MASK64, (i ^ 0x5555555555555555) & MASK64)


def load16(pg, o):
    return pg[o] | (pg[o + 1] << 8)


def load32(pg, o):
    return pg[o] | (pg[o + 1] << 8) | (pg[o + 2] << 16) | (pg[o + 3] << 24)


def store16(pg, o, v):
    pg[o] = v & 255
    pg[o + 1] = (v >> 8) & 255


def store32(pg, o, v):
    pg[o] = v & 255
    pg[o + 1] = (v >> 8) & 255
    pg[o + 2] = (v >> 16) & 255
    pg[o + 3] = (v >> 24) & 255


def zero_page():
    return bytearray(PAGE)


class Engine:
    def __init__(self):
        self.pages = [zero_page()]
        self.root = 0
        self.wal = bytearray()
        self.next_lsn = 0
        self.dirty = set()
        self.commit_seq = 0
        self.commits = 0
        self.versions = {}
        # header magic/version/page size
        store32(self.pages[0], 0, 0x42444C42)
        store32(self.pages[0], 4, 1)
        store32(self.pages[0], 8, PAGE)

    def alloc(self):
        pid = len(self.pages)
        self.pages.append(zero_page())
        self.dirty.add(pid)
        return pid

    def sync_header(self):
        pg = self.pages[0]
        store32(pg, 0, 0x42444C42)
        store32(pg, 4, 1)
        store32(pg, 8, PAGE)
        store32(pg, 12, len(self.pages))
        store32(pg, 16, 0)
        store32(pg, 20, 0)
        store32(pg, 24, 0)
        pg[28:36] = self.commit_seq.to_bytes(8, "little")
        pg[36:44] = self.next_lsn.to_bytes(8, "little")

    def log_dirty(self):
        if not self.dirty:
            return
        pages = list(self.dirty)
        if 0 not in self.dirty:
            pages.append(0)
        records = len(pages) + 2
        lsn = self.next_lsn
        self.next_lsn = lsn + records
        self.sync_header()
        wal = self.wal

        def rec(kind, payload=b""):
            nonlocal lsn
            body = lsn.to_bytes(8, "little") + bytes([kind]) + payload
            lsn += 1
            wal.extend(len(body).to_bytes(4, "little"))
            wal.extend(zlib.crc32(body).to_bytes(4, "little"))
            wal.extend(body)

        rec(WK_BEGIN)
        for pid in pages:
            rec(WK_PAGE_IMAGE, pid.to_bytes(4, "little") + bytes(self.pages[pid]))
        rec(WK_COMMIT)
        self.dirty = set()

    def create_table(self):
        root = self.alloc()
        pg = self.pages[root]
        pg[0] = LEAF
        store16(pg, 1, 0)
        store32(pg, 8, 0)
        store16(pg, 3, PAGE)
        self.root = root
        self.log_dirty()
        self.commits += 1

    def begin(self):
        return {"snapshot": self.commit_seq, "writes": []}

    def txn_put(self, txn, k, v):
        txn["writes"].append((k, v))

    def commit(self, txn):
        self.commit_seq += 1
        seq = self.commit_seq
        for k, v in txn["writes"]:
            self.versions[k] = seq
            root, _ = btree_put(self, self.root, k, v)
            self.root = root
        self.commits += 1
        self.log_dirty()
        return seq

    def autocommit_put(self, k, v):
        t = self.begin()
        self.txn_put(t, k, v)
        self.commit(t)

    def get(self, k):
        return btree_get(self, self.root, k)


# ---------------------------------------------------------------- B+tree pages
def leaf_decode(pg):
    n = unpack_from("<H", pg, 1)[0]
    out = []
    ap = out.append
    for i in range(n):
        ko, kl, vo, vl = unpack_from("<HHHH", pg, HEADER + i * SLOT)
        ap((bytes(pg[ko:ko + kl]), bytes(pg[vo:vo + vl])))
    return out


def int_decode(pg):
    n = unpack_from("<H", pg, 1)[0]
    out = []
    ap = out.append
    for i in range(n):
        s = HEADER + i * SLOT
        ko, kl = unpack_from("<HH", pg, s)
        ch = unpack_from("<I", pg, s + 4)[0]
        ap((bytes(pg[ko:ko + kl]), ch))
    return out


def leaf_size(entries):
    total = HEADER + len(entries) * SLOT
    for k, v in entries:
        total += len(k) + len(v)
    return total


def encode_leaf(entries, nxt):
    pg = zero_page()
    pg[0] = LEAF
    pack_into("<H", pg, 1, len(entries))
    pack_into("<I", pg, 8, nxt)
    off = PAGE
    for i, (k, v) in enumerate(entries):
        kl = len(k)
        vl = len(v)
        off -= kl + vl
        pg[off:off + kl] = k
        pg[off + kl:off + kl + vl] = v
        pack_into("<HHHH", pg, HEADER + i * SLOT, off, kl, off + kl, vl)
    pack_into("<H", pg, 3, off)
    return pg


def int_size(entries):
    total = HEADER + len(entries) * SLOT
    for k, _ in entries:
        total += len(k)
    return total


def encode_internal(entries, child0):
    pg = zero_page()
    pg[0] = INTERNAL
    pack_into("<H", pg, 1, len(entries))
    pack_into("<I", pg, 8, child0)
    off = PAGE
    for i, (k, ch) in enumerate(entries):
        kl = len(k)
        off -= kl
        pg[off:off + kl] = k
        pack_into("<HHI", pg, HEADER + i * SLOT, off, kl, ch)
    pack_into("<H", pg, 3, off)
    return pg


def leaf_lower_bound(pg, key):
    lo, hi = 0, unpack_from("<H", pg, 1)[0]
    while lo < hi:
        mid = (lo + hi) // 2
        ko, kl = unpack_from("<HH", pg, HEADER + mid * SLOT)
        pk = bytes(pg[ko:ko + kl])
        if pk == key:
            return mid, True
        if pk < key:
            lo = mid + 1
        else:
            hi = mid
    return lo, False


def int_route(pg, key):
    lo, hi = 0, unpack_from("<H", pg, 1)[0]
    while lo < hi:
        mid = (lo + hi) // 2
        ko, kl = unpack_from("<HH", pg, HEADER + mid * SLOT)
        if bytes(pg[ko:ko + kl]) <= key:
            lo = mid + 1
        else:
            hi = mid
    return lo


def find_leaf(eng, root, key):
    pid = root
    while True:
        pg = eng.pages[pid]
        if pg[0] != INTERNAL:
            return pid
        idx = int_route(pg, key)
        if idx == 0:
            pid = load32(pg, 8)
        else:
            pid = load32(pg, HEADER + (idx - 1) * SLOT + 4)


def btree_get(eng, root, key):
    pid = find_leaf(eng, root, key)
    pg = eng.pages[pid]
    idx, found = leaf_lower_bound(pg, key)
    if not found:
        return None
    vo, vl = unpack_from("<HH", pg, HEADER + idx * SLOT + 4)
    return bytes(pg[vo:vo + vl])


def leaf_insert(eng, pid, key, val):
    pg = eng.pages[pid]
    nxt = load32(pg, 8)
    idx, found = leaf_lower_bound(pg, key)
    entries = leaf_decode(pg)
    inserted = not found
    if found:
        entries[idx] = (entries[idx][0], val)
    else:
        entries.insert(idx, (key, val))
    if leaf_size(entries) <= PAGE:
        eng.pages[pid] = encode_leaf(entries, nxt)
        eng.dirty.add(pid)
        return False, b"", 0, inserted
    mid = len(entries) // 2
    left, right = entries[:mid], entries[mid:]
    promoted = right[0][0]
    rid = eng.alloc()
    eng.pages[pid] = encode_leaf(left, rid)
    eng.pages[rid] = encode_leaf(right, nxt)
    eng.dirty.add(pid)
    eng.dirty.add(rid)
    return True, promoted, rid, inserted


def insert_rec(eng, pid, key, val):
    pg = eng.pages[pid]
    if pg[0] == LEAF:
        return leaf_insert(eng, pid, key, val)
    idx = int_route(pg, key)
    child0 = load32(pg, 8)
    child = child0 if idx == 0 else load32(pg, HEADER + (idx - 1) * SLOT + 4)
    split, pkey, right, inserted = insert_rec(eng, child, key, val)
    if not split:
        return False, b"", 0, inserted
    entries = int_decode(pg)
    entries.insert(idx, (pkey, right))
    if int_size(entries) <= PAGE:
        eng.pages[pid] = encode_internal(entries, child0)
        eng.dirty.add(pid)
        return False, b"", 0, inserted
    total = len(entries)
    mid = total // 2
    promoted = entries[mid][0]
    left = entries[:mid]
    right_entries = entries[mid + 1:]
    right_child0 = entries[mid][1]
    rid = eng.alloc()
    eng.pages[pid] = encode_internal(left, child0)
    eng.pages[rid] = encode_internal(right_entries, right_child0)
    eng.dirty.add(pid)
    eng.dirty.add(rid)
    return True, promoted, rid, inserted


def btree_put(eng, root, key, val):
    if root == 0:
        pid = eng.alloc()
        pg = encode_leaf([(key, val)], 0)
        eng.pages[pid] = pg
        eng.dirty.add(pid)
        return pid, True
    split, pkey, right, inserted = insert_rec(eng, root, key, val)
    if not split:
        return root, inserted
    nroot = eng.alloc()
    eng.pages[nroot] = encode_internal([(pkey, right)], root)
    eng.dirty.add(nroot)
    return nroot, inserted


def btree_delete(eng, root, key):
    pid = find_leaf(eng, root, key)
    pg = eng.pages[pid]
    idx, found = leaf_lower_bound(pg, key)
    if not found:
        return False
    nxt = load32(pg, 8)
    entries = leaf_decode(pg)
    del entries[idx]
    eng.pages[pid] = encode_leaf(entries, nxt)
    eng.dirty.add(pid)
    return True


def btree_scan(eng, root, low, low_incl, high, high_incl, has_high, limit):
    out = []
    pid = find_leaf(eng, root, low)
    pg = eng.pages[pid]
    idx, found = leaf_lower_bound(pg, low)
    start = idx if (not found or low_incl) else idx + 1
    while True:
        pg = eng.pages[pid]
        if pg[0] != LEAF:
            break
        n = load16(pg, 1)
        s = start
        while s < n:
            ko, kl, vo, vl = unpack_from("<HHHH", pg, HEADER + s * SLOT)
            k = bytes(pg[ko:ko + kl])
            if has_high:
                if k > high or (k == high and not high_incl):
                    return out
            out.append((k, bytes(pg[vo:vo + vl])))
            if limit and len(out) >= limit:
                return out
            s += 1
        nxt = load32(pg, 8)
        if nxt == 0:
            break
        pid = nxt
        start = 0
    return out


def replay(eng_wal):
    """Parses the WAL and returns (pages dict pid->bytes, commits, images, torn_bytes)."""
    log = eng_wal
    pos = 0
    n = len(log)
    pages = {}
    commits = 0
    images = 0
    pending = []
    active = False
    while True:
        if pos + 8 > n:
            break
        blen = load32(log, pos)
        if blen < 9 or pos + 8 + blen > n:
            break
        want = load32(log, pos + 4)
        body = bytes(log[pos + 8:pos + 8 + blen])
        if zlib.crc32(body) != want:
            break
        lsn = int.from_bytes(body[:8], "little")
        kind = body[8]
        payload = body[9:]
        if kind == WK_BEGIN:
            pending = []
            active = True
        elif kind == WK_PAGE_IMAGE:
            if active and len(payload) >= 4 + PAGE:
                pending.append((load32(payload, 0), payload[4:4 + PAGE]))
        elif kind == WK_COMMIT:
            if active:
                for pid, img in pending:
                    pages[pid] = img
                    images += 1
                commits += 1
            pending = []
            active = False
        elif kind == WK_ABORT:
            pending = []
            active = False
        pos += 8 + blen
    return pages, commits, images, n - pos


def run(n, lookup_only=False):
    # 1) one-transaction inserts
    eng = Engine()
    eng.create_table()
    t0 = time.perf_counter_ns()
    txn = eng.begin()
    for i in range(n):
        eng.txn_put(txn, key_of(i), val_of(i))
    eng.commit(txn)
    t1 = time.perf_counter_ns()
    insert_txn_ns = t1 - t0

    # 2) point lookups
    t0 = time.perf_counter_ns()
    hits = 0
    for i in range(n):
        if eng.get(key_of(i)) is not None:
            hits += 1
    t1 = time.perf_counter_ns()
    lookup_ns = t1 - t0

    auto_ns = scan_ns = upd_ns = replay_ns = scan_rows = 0
    upd_count = 0
    wal_bytes = len(eng.wal)
    commits = eng.commits
    if not lookup_only:
        # 3) range scans of 100 rows
        span = n - 100 if n > 100 else 1
        t0 = time.perf_counter_ns()
        for i in range(n):
            start = i % span
            k = key_of(start)
            rows = btree_scan(eng, eng.root, k, True, b"", True, False, 100)
            scan_rows += len(rows)
        t1 = time.perf_counter_ns()
        scan_ns = t1 - t0

        # 4) updates in one transaction
        upd_count = min(n, 50000)
        t0 = time.perf_counter_ns()
        txn = eng.begin()
        for i in range(upd_count):
            eng.txn_put(txn, key_of(i), val_of(i + 1000000))
        eng.commit(txn)
        t1 = time.perf_counter_ns()
        upd_ns = t1 - t0
        wal_bytes = len(eng.wal)
        commits = eng.commits

        # 5) replay whole WAL
        t0 = time.perf_counter_ns()
        replay(eng.wal)
        t1 = time.perf_counter_ns()
        replay_ns = t1 - t0

        # 6) autocommit inserts
        auto = Engine()
        auto.create_table()
        t0 = time.perf_counter_ns()
        for i in range(n):
            auto.autocommit_put(key_of(i), val_of(i))
        t1 = time.perf_counter_ns()
        auto_ns = t1 - t0

    return {
        "n": n,
        "insert_txn_ns": insert_txn_ns,
        "insert_autocommit_ns": auto_ns,
        "lookup_ns": lookup_ns,
        "range_scan_ns": scan_ns,
        "update_ns": upd_ns,
        "wal_replay_ns": replay_ns,
        "wal_bytes": wal_bytes,
        "hits": hits,
        "scanned_rows": scan_rows,
        "updates": upd_count,
        "commits": commits,
        "lookup_only": lookup_only,
    }


def main():
    args = [a for a in sys.argv[1:]]
    lookup_only = "--lookup-only" in args
    args = [a for a in args if a != "--lookup-only"]
    n = int(args[0]) if args else 50000
    print(json.dumps(run(n, lookup_only)))


if __name__ == "__main__":
    main()
