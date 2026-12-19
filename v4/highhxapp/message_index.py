"""Derived room message search. Always intersect matches with the caller's visible rows."""
import re
import sqlite3


def restrict(db,text,where,values):
    if not isinstance(text,str) or len(text)>150 or "\0" in text:
        raise ValueError("Enter up to 150 characters for full-text search.")
    parts=re.findall(r'"([^"]+)"|([^\s"]+)',text)
    if not parts or text.count('"')%2 or len(parts)>15:
        raise ValueError("Enter 1 to 15 words or quoted phrases.")
    terms=[]
    for phrase,word in parts:
        prefix=word.endswith("*")
        value=phrase or (word[:-1] if prefix else word)
        if not re.search(r"[^\W_]",value):
            raise ValueError("Include letters or digits in each search term.")
        terms.append('"'+value+'"'+('*' if prefix else ''))
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='chat_index' AND type='table'").fetchone():
        try:
            db.execute("""CREATE VIRTUAL TABLE chat_index USING fts5(body,content='messages',content_rowid='id',
                tokenize='unicode61 remove_diacritics 2')""")
        except sqlite3.OperationalError as exc:
            if "no such module" in str(exc):
                raise ValueError("This SQLite build lacks FTS5. Use standard message search.") from None
            raise
        db.execute("""CREATE TRIGGER chat_insert AFTER INSERT ON messages BEGIN
            INSERT INTO chat_index(rowid,body) VALUES(NEW.id,NEW.body); END""")
        db.execute("""CREATE TRIGGER chat_delete AFTER DELETE ON messages BEGIN
            INSERT INTO chat_index(chat_index,rowid,body) VALUES('delete',OLD.id,OLD.body); END""")
        db.execute("""CREATE TRIGGER chat_edit AFTER UPDATE OF body ON messages BEGIN
            INSERT INTO chat_index(chat_index,rowid,body) VALUES('delete',OLD.id,OLD.body);
            INSERT INTO chat_index(rowid,body) VALUES(NEW.id,NEW.body); END""")
        db.execute("INSERT INTO chat_index(chat_index) VALUES('rebuild')")
    where.append("id IN (SELECT rowid FROM chat_index WHERE chat_index MATCH ?)")
    values.append(" AND ".join(terms))
