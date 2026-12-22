from twiggy import auth, service, tools
from twiggy.db import connect
from twiggy.errors import ToolError


def mkuser(diet="nonveg", allergens=(), city="Bengaluru", budget=None):
    with connect() as c:
        uid = auth.create_user(c, diet=diet, allergens=list(allergens), city=city,
                               budget_rupees=budget, is_eval=True)
        return c.execute("SELECT * FROM users WHERE id=%s", (uid,)).fetchone()


def call(fn, user, **kw):
    """Run one service call in its own transaction, like a real request."""
    err = None
    with connect() as c:
        try:
            return tools.execute(c, user, fn, kw)
        except ToolError as e:
            err = e            # leave the connection block normally so kept writes are committed
    raise err


def cart_add(user, dish_id, quantity=1, **kw):
    return call(service.add_to_cart, user, dish_id=dish_id, quantity=quantity, **kw)


def sql(q, *args):
    with connect() as c:
        cur = c.execute(q, args)
        return cur.fetchall() if cur.description else None
