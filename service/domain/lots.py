"""Seal per-shift lot books so silent inspections can be drawn for disassembly."""
from ..codec import payload_hash
from ..errors import ServiceError
from .editions import identifier, integer

MAX_RECEIPTS = 8
MAX_LOTS = 8
MAX_WISHES = 2


def configure(db):
    db.execute('''CREATE TABLE IF NOT EXISTS shift_lot_book(
        shift TEXT PRIMARY KEY, scope TEXT NOT NULL, epoch INTEGER NOT NULL,
        lots INTEGER NOT NULL, request_hash TEXT NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS shift_lot(
        shift TEXT NOT NULL REFERENCES shift_lot_book(shift), lot INTEGER NOT NULL,
        first_receipt TEXT NOT NULL REFERENCES dispatch_receipt(receipt),
        second_receipt TEXT NOT NULL REFERENCES dispatch_receipt(receipt),
        PRIMARY KEY(shift, lot)
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS shift_lot_wish(
        shift TEXT NOT NULL REFERENCES shift_lot_book(shift), position INTEGER NOT NULL,
        first_receipt TEXT NOT NULL, second_receipt TEXT NOT NULL, count INTEGER NOT NULL,
        PRIMARY KEY(shift, position)
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS shift_lot_draw(
        shift TEXT PRIMARY KEY REFERENCES shift_lot_book(shift), lot INTEGER NOT NULL
    )''')


def pair(value, label, known):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f'{label} must name two receipts')
    first, second = sorted(identifier(item, label) for item in value)
    if first == second:
        raise ValueError(f'{label} must name two different receipts')
    if first not in known or second not in known:
        raise ValueError(f'{label} names a receipt outside the shift')
    return first, second


def arrange(receipts, allowed, lots, wishes):
    """Lay out a sealed book: every receipt appears in the same number of lots.

    Both wishes are fulfilled when one book can do so; otherwise the chosen book
    is never dominated by another feasible book, and ties break toward balanced
    fulfilment and then the lexicographically smallest book.
    """
    count = len(receipts)
    if (2 * lots) % count:
        return None
    need = 2 * lots // count
    position = {receipt: index for index, receipt in enumerate(receipts)}
    partners = [[] for _ in receipts]
    for first, second in allowed:
        partners[position[first]].append(position[second])
        partners[position[second]].append(position[first])
    for options in partners:
        options.sort()
    wished = [((position[first], position[second]), wanted) for (first, second), wanted in wishes]
    remaining = [need] * count
    edges = []
    best = None

    def score():
        tally = {}
        for edge in edges:
            tally[edge] = tally.get(edge, 0) + 1
        granted = [min(tally.get(pair, 0), wanted) for pair, wanted in wished]
        return sum(granted), min(granted) if granted else 0

    def search(vertex, last):
        nonlocal best
        for partner in partners[vertex]:
            if partner < last or remaining[partner] == 0:
                continue
            remaining[vertex] -= 1
            remaining[partner] -= 1
            edges.append((vertex, partner))
            if remaining[vertex]:
                search(vertex, partner)
            else:
                following = next((i for i in range(vertex + 1, count) if remaining[i]), None)
                if following is None:
                    candidate = (score(), tuple(edges))
                    if best is None or candidate[0] > best[0] or (candidate[0] == best[0]
                                                                  and candidate[1] < best[1]):
                        best = candidate
                else:
                    search(following, 0)
            edges.pop()
            remaining[vertex] += 1
            remaining[partner] += 1

    search(0, 0)
    if best is None:
        return None
    return [(receipts[first], receipts[second]) for first, second in best[1]]


def seal(db, data):
    shift = identifier(data['shift'], 'shift')
    receipts = data['receipts']
    if not isinstance(receipts, list) or not 2 <= len(receipts) <= MAX_RECEIPTS:
        raise ValueError('receipts must list 2-8 receipts')
    receipts = [identifier(item, 'receipts') for item in receipts]
    if len(set(receipts)) != len(receipts):
        raise ValueError('receipts must not repeat')
    lots = integer(data['lots'], 'lots', 1, MAX_LOTS)
    known = set(receipts)
    raw_pairs = data.get('pairs', [])
    if not isinstance(raw_pairs, list):
        raise ValueError('pairs must list the receipt pairs allowed to share one stop')
    allowed = [pair(item, 'pairs', known) for item in raw_pairs]
    if len(set(allowed)) != len(allowed):
        raise ValueError('pairs must not repeat')
    allowed = sorted(set(allowed))
    wishes = data.get('wishes', [])
    if not isinstance(wishes, list) or len(wishes) > MAX_WISHES:
        raise ValueError('wishes must name at most two pairs')
    wanted = []
    for item in wishes:
        if not isinstance(item, dict):
            raise ValueError('Each wish must be an object')
        wished_pair = pair(item['pair'], 'wishes', known)
        if wished_pair not in set(allowed):
            raise ValueError('A wished pair must be allowed to share one stop')
        wanted.append((wished_pair, integer(item['count'], 'count', 1, lots)))
    wanted = sorted(wanted)
    scope = epoch = None
    for receipt in receipts:
        row = db.execute('SELECT scope, epoch FROM dispatch_receipt WHERE receipt=?', (receipt,)).fetchone()
        if row is None:
            raise ServiceError(404, 'unknown_receipt', 'Receipt does not exist')
        if scope is None:
            scope, epoch = row['scope'], row['epoch']
        elif (scope, epoch) != (row['scope'], row['epoch']):
            raise ServiceError(409, 'mixed_shift_receipts',
                             'Receipts must share one scope and publication epoch')
    signature = payload_hash({'shift': shift, 'receipts': sorted(receipts), 'lots': lots,
                              'pairs': [list(pair) for pair in allowed],
                              'wishes': [[list(pair), count] for pair, count in wanted]})
    existing = db.execute('SELECT request_hash FROM shift_lot_book WHERE shift=?', (shift,)).fetchone()
    if existing is not None:
        if existing['request_hash'] != signature:
            raise ServiceError(409, 'shift_sealed', 'Shift lot book is already sealed')
        return {**book(db, {'shift': shift}), 'reused': True}
    arranged = arrange(sorted(receipts), allowed, lots, wanted)
    if arranged is None:
        raise ServiceError(409, 'shift_not_arrangeable', 'No lot book satisfies the shift constraints')
    db.execute('INSERT INTO shift_lot_book VALUES(?,?,?,?,?)', (shift, scope, epoch, lots, signature))
    for number, (first, second) in enumerate(arranged, 1):
        db.execute('INSERT INTO shift_lot VALUES(?,?,?,?)', (shift, number, first, second))
    for position, ((first, second), count) in enumerate(wanted):
        db.execute('INSERT INTO shift_lot_wish VALUES(?,?,?,?,?)', (shift, position, first, second, count))
    return {**book(db, {'shift': shift}), 'reused': False}


def book(db, data):
    shift = identifier(data['shift'], 'shift')
    head = db.execute('SELECT * FROM shift_lot_book WHERE shift=?', (shift,)).fetchone()
    if head is None:
        raise ServiceError(404, 'unknown_shift', 'Shift lot book does not exist')
    rows = db.execute('''SELECT lot, first_receipt, second_receipt FROM shift_lot
        WHERE shift=? ORDER BY lot''', (shift,)).fetchall()
    tally = {}
    for row in rows:
        key = (row['first_receipt'], row['second_receipt'])
        tally[key] = tally.get(key, 0) + 1
    wishes = [{'pair': [row['first_receipt'], row['second_receipt']], 'count': row['count'],
               'granted': tally.get((row['first_receipt'], row['second_receipt']), 0)}
              for row in db.execute('SELECT * FROM shift_lot_wish WHERE shift=? ORDER BY position', (shift,))]
    drawn = db.execute('SELECT lot FROM shift_lot_draw WHERE shift=?', (shift,)).fetchone()
    winning = None
    if drawn is not None:
        pair_row = next(row for row in rows if row['lot'] == drawn['lot'])
        winning = {'lot': drawn['lot'], 'receipts': [pair_row['first_receipt'], pair_row['second_receipt']]}
    return {'shift': shift, 'scope': head['scope'], 'epoch': head['epoch'],
            'lots': [{'lot': row['lot'], 'receipts': [row['first_receipt'], row['second_receipt']]}
                     for row in rows],
            'wishes': wishes, 'drawn': winning}


def draw(db, data):
    shift = identifier(data['shift'], 'shift')
    head = db.execute('SELECT lots FROM shift_lot_book WHERE shift=?', (shift,)).fetchone()
    if head is None:
        raise ServiceError(404, 'unknown_shift', 'Shift lot book does not exist')
    lot = integer(data['lot'], 'lot', 1, head['lots'])
    row = db.execute('SELECT first_receipt, second_receipt FROM shift_lot WHERE shift=? AND lot=?',
                     (shift, lot)).fetchone()
    receipts = [row['first_receipt'], row['second_receipt']]
    existing = db.execute('SELECT lot FROM shift_lot_draw WHERE shift=?', (shift,)).fetchone()
    if existing is not None:
        if existing['lot'] != lot:
            raise ServiceError(409, 'draw_clash', 'Shift lottery already drew another lot')
        return {'shift': shift, 'lot': lot, 'receipts': receipts, 'reused': True}
    db.execute('INSERT INTO shift_lot_draw VALUES(?,?)', (shift, lot))
    return {'shift': shift, 'lot': lot, 'receipts': receipts, 'reused': False}


def authorized(db, receipt):
    """A silent receipt may be disassembled once its shift drew a lot containing it."""
    return db.execute('''SELECT 1 FROM shift_lot lot
        JOIN shift_lot_draw draw ON draw.shift=lot.shift AND draw.lot=lot.lot
        WHERE lot.first_receipt=? OR lot.second_receipt=? LIMIT 1''',
                      (receipt, receipt)).fetchone() is not None
