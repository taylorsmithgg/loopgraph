from lib.slug import slugify


def post_url(title):
    return f"/posts/{slugify(title)}"
