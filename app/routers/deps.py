from fastapi import Query


class Pagination:
    def __init__(
        self,
        limit: int = Query(50, ge=1, le=200, description="Page size"),
        offset: int = Query(0, ge=0, description="Items to skip"),
    ):
        self.limit = limit
        self.offset = offset
