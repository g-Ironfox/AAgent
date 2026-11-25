"""In-memory Mongo-like collections shared by environment and runtime tests."""

from pymongo.errors import DuplicateKeyError, ServerSelectionTimeoutError

_MISSING = object()


class FakeCursor(list):
    def sort(self, key, direction=1):
        return FakeCursor(sorted(self, key=lambda item: item.get(key, 0), reverse=direction < 0))

    def limit(self, count):
        return FakeCursor(self[:count])


def _get(document, dotted):
    value = document
    for part in dotted.split("."):
        if not isinstance(value, dict) or part not in value:
            return _MISSING
        value = value[part]
    return value


def _matches(document, query):
    for key, expected in query.items():
        if key == "$or":
            if not any(_matches(document, item) for item in expected):
                return False
            continue
        if key == "$and":
            if not all(_matches(document, item) for item in expected):
                return False
            continue
        actual = _get(document, key)
        if isinstance(expected, dict):
            if "$lt" in expected and not (actual is not _MISSING and actual < expected["$lt"]):
                return False
            if "$ne" in expected and actual == expected["$ne"]:
                return False
            if "$exists" in expected and (actual is not _MISSING) != expected["$exists"]:
                return False
            if "$in" in expected and actual not in expected["$in"]:
                return False
        elif actual != expected:
            return False
    return True


def _project(document, projection):
    if not projection:
        return dict(document)
    if all(value == 0 for value in projection.values()):
        return {key: value for key, value in document.items() if key not in projection}
    return {
        key: value for key, value in document.items()
        if projection.get(key) or any(
            field.split(".", 1)[0] == key for field, include in projection.items()
            if include and "." in field
        )
    }


class FakeCollection:
    def __init__(self, fail=False):
        self.documents = []
        self.fail = fail
        self.indexes = []

    def _check(self):
        if self.fail:
            raise ServerSelectionTimeoutError("MongoDB unavailable")

    def create_index(self, keys, **options):
        self._check()
        self.indexes.append((keys, options))

    def find(self, query=None, projection=None):
        self._check()
        return FakeCursor([
            _project(document, projection)
            for document in self.documents if _matches(document, query or {})
        ])

    def find_one(self, query, projection=None):
        self._check()
        for document in self.documents:
            if _matches(document, query):
                return _project(document, projection)
        return None

    def find_one_and_update(self, query, update, upsert=False, return_document=None):
        self._check()
        document = next((item for item in self.documents if _matches(item, query)), None)
        if document is None:
            if not upsert:
                return None
            document = {"_id": query["_id"], **update.get("$setOnInsert", {})}
            self.documents.append(document)
        if "$inc" in update:
            for key, amount in update["$inc"].items():
                document[key] = document.get(key, 0) + amount
        return dict(document)

    def insert_one(self, document):
        self._check()
        if any(item.get("_id") == document["_id"] for item in self.documents):
            raise DuplicateKeyError("duplicate _id", details={"keyPattern": {"_id": 1}})
        if (
            document.get("workspace_id")
            and document.get("name")
            and any(
                item.get("workspace_id") == document["workspace_id"]
                and item.get("name") == document["name"]
                for item in self.documents
            )
        ):
            raise DuplicateKeyError(
                "duplicate filename",
                details={"keyPattern": {"workspace_id": 1, "name": 1}},
            )
        self.documents.append(dict(document))

    def replace_one(self, query, document, upsert=False):
        self._check()
        for index, current in enumerate(self.documents):
            if _matches(current, query):
                self.documents[index] = dict(document)
                return
        if upsert:
            self.documents.append(dict(document))

    def delete_one(self, query):
        self._check()
        for index, current in enumerate(self.documents):
            if _matches(current, query):
                del self.documents[index]
                return

    def delete_many(self, query):
        self._check()
        self.documents = [item for item in self.documents if not _matches(item, query)]
