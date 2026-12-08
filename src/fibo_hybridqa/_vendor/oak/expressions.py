"""Bounded arithmetic/comparison trees. Never evaluate Python or generated source."""
from decimal import Decimal
import math


def number(value):
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool) and math.isfinite(value)


def evaluate(node, props, depth=0):
    if depth > 16:
        raise ValueError("Expression exceeds depth limit")
    if node is None or isinstance(node, (str, bool)):
        return node
    if number(node):
        return Decimal(str(node))
    if not isinstance(node, dict):
        raise ValueError("Expression must be a literal, field, or operator object")
    if set(node) == {"field"}:
        return props[node["field"]]
    op = node.get("op")
    if op == "if" and set(node) == {"op", "condition", "then", "else"}:
        branch = "then" if evaluate(node["condition"], props, depth + 1) else "else"
        return evaluate(node[branch], props, depth + 1)
    if op == "not" and set(node) == {"op", "value"}:
        return not evaluate(node["value"], props, depth + 1)
    if set(node) != {"op", "left", "right"}:
        raise ValueError("Binary expressions need op,left,right")
    left = evaluate(node["left"], props, depth + 1)
    if op == "and" and not left:
        return False
    if op == "or" and left:
        return True
    right = evaluate(node["right"], props, depth + 1)
    if op in ("and", "or"):
        return bool(left and right) if op == "and" else bool(left or right)
    if op in ("eq", "ne"):
        return (left == right) if op == "eq" else (left != right)
    if left is None or right is None:
        return False if op in ("lt", "le", "gt", "ge") else None
    if op in ("lt", "le", "gt", "ge"):
        if number(left) and number(right):
            left, right = Decimal(str(left)), Decimal(str(right))
        return {"lt": lambda: left < right, "le": lambda: left <= right,
                "gt": lambda: left > right, "ge": lambda: left >= right}[op]()
    if not number(left) or not number(right):
        raise ValueError("Arithmetic operands must be numeric")
    left, right = Decimal(str(left)), Decimal(str(right))
    if op == "add":
        return left + right
    if op == "subtract":
        return left - right
    if op == "multiply":
        return left * right
    if op == "divide" and right:
        return left / right
    raise ValueError("Unsupported expression operation or division by zero")


def fields(node, depth=0):
    if depth > 16:
        raise ValueError("Expression exceeds depth limit")
    if node is None or isinstance(node, (str, bool)) or number(node):
        return []
    if not isinstance(node, dict):
        raise ValueError("Invalid expression")
    if set(node) == {"field"}:
        return [node["field"]]
    op = node.get("op")
    if op == "if" and set(node) == {"op", "condition", "then", "else"}:
        return sum((fields(node[k], depth + 1) for k in ("condition", "then", "else")), [])
    if op == "not" and set(node) == {"op", "value"}:
        return fields(node["value"], depth + 1)
    if op not in {"and", "or", "eq", "ne", "lt", "le", "gt", "ge", "add", "subtract", "multiply", "divide"} or set(node) != {"op", "left", "right"}:
        raise ValueError("Unsupported expression shape")
    return fields(node["left"], depth + 1) + fields(node["right"], depth + 1)
