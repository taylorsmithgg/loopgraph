from blog.urls import post_url


def test_plain_title():
    assert post_url("Hello World") == "/posts/hello-world"


def test_symbols_become_words():
    assert post_url("C++ & Rust: a comparison") == "/posts/c-plus-plus-and-rust-a-comparison"
