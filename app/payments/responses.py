from typing import TypedDict


class BodyError(TypedDict):
    detail: str


class ValidationIssue(TypedDict):
    type: str
    loc: list[str | int]
    msg: str


class ErrorCode(TypedDict):
    code: str


class Rejection(ErrorCode):
    message: str


class InvalidBatch(TypedDict):
    detail: list[ValidationIssue] | Rejection


class ServiceError(TypedDict):
    detail: ErrorCode
