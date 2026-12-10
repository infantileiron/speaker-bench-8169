VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    body TEXT NOT NULL,
    withdrawn INTEGER NOT NULL CHECK(withdrawn IN (0,1))
);
CREATE TABLE IF NOT EXISTS changes (
    change_no INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    body TEXT NOT NULL,
    withdrawn INTEGER NOT NULL,
    UNIQUE (document_id, sequence)
);
CREATE TABLE IF NOT EXISTS policies (
    revision INTEGER PRIMARY KEY AUTOINCREMENT,
    body TEXT NOT NULL,
    author TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS releases (
    generation INTEGER PRIMARY KEY AUTOINCREMENT,
    revision INTEGER NOT NULL REFERENCES policies(revision),
    parent INTEGER REFERENCES releases(generation),
    high_water INTEGER NOT NULL,
    checksum TEXT NOT NULL,
    reason TEXT NOT NULL,
    actor TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS release_documents (
    generation INTEGER NOT NULL REFERENCES releases(generation),
    document_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (generation, document_id)
);
CREATE TABLE IF NOT EXISTS postings (
    generation INTEGER NOT NULL REFERENCES releases(generation),
    term TEXT NOT NULL,
    document_id TEXT NOT NULL,
    frequency INTEGER NOT NULL,
    PRIMARY KEY (generation, term, document_id)
);
CREATE TABLE IF NOT EXISTS live (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    generation INTEGER NOT NULL REFERENCES releases(generation)
);
CREATE TABLE IF NOT EXISTS journal (
    event INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    generation INTEGER,
    details TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS requests (
    actor TEXT NOT NULL,
    key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    response TEXT NOT NULL,
    PRIMARY KEY (actor, key)
);
CREATE TABLE IF NOT EXISTS impressions (
    id TEXT PRIMARY KEY,
    actor TEXT NOT NULL,
    generation INTEGER NOT NULL,
    ids TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS responses (
    impression TEXT NOT NULL REFERENCES impressions(id) ON DELETE CASCADE,
    item TEXT NOT NULL,
    event TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (impression, item, event)
);
CREATE INDEX IF NOT EXISTS changes_by_document ON changes(document_id, change_no DESC);
CREATE INDEX IF NOT EXISTS impression_actor ON impressions(actor, generation);
CREATE INDEX IF NOT EXISTS journal_generation ON journal(generation, event DESC);
CREATE TABLE IF NOT EXISTS effect_versions (
    code TEXT PRIMARY KEY,
    role TEXT NOT NULL CHECK(role IN ('previous','current')),
    title TEXT NOT NULL,
    ordinal INTEGER NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS effect_queries (
    code TEXT NOT NULL REFERENCES effect_versions(code),
    query_id TEXT NOT NULL,
    candidates INTEGER NOT NULL CHECK(candidates >= 0),
    status TEXT NOT NULL CHECK(status IN ('open','selected','abandoned')),
    arrived_seq INTEGER NOT NULL,
    PRIMARY KEY (code, query_id)
);
CREATE TABLE IF NOT EXISTS effect_choices (
    code TEXT NOT NULL,
    query_id TEXT NOT NULL,
    guest_id TEXT NOT NULL,
    delivery_key TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT 'duty-desk',
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, query_id, guest_id)
);
CREATE TABLE IF NOT EXISTS effect_state (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    revision INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS effect_query_status ON effect_queries(code, status);
CREATE INDEX IF NOT EXISTS effect_choice_query ON effect_choices(code, query_id);
"""
