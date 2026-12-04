"""Query engine (implement me)."""


class QueryError(ValueError):
    pass


def load_csv_dir(path):
    raise NotImplementedError("load_csv_dir is not implemented")


def query(sql, tables):
    raise NotImplementedError("query is not implemented")
