"""1.7.1: what the local model misread in calls that go out, each fixed at its rule, and beside it what must still be found.
The model is a stand-in that makes the same mistakes. Every value is made up."""
import datetime
import json
import random
import string
import time

import pytest
from test_outgoing_retry import model, pre  # noqa: F401

from cloakroom import engine, hook, safe

pytestmark = pytest.mark.usefixtures("every_find_stops")  # what is found, guess or not

R = random.Random(1713)
TAIL = "".join(R.choices(string.ascii_letters + string.digits, k=44))
KEY = "sk_" + "live_" + "".join(R.choices(string.ascii_letters + string.digits, k=28))
NOTE = "mcp__crm__note"
MAIL = "mcp__0a1b2c3d__search_threads"
WHO = "mira.holt" + "@" + "lantern-post.com"


def goes(tool, args):
    return pre(tool, args)[0] == "runs"


def test_signs_and_accents_reach_the_detectors_as_they_are(model):  # noqa: F811
    model["u25cb"] = "SECRET"
    assert goes(NOTE, {"text": "✓ done\n○ next – café"})
    assert hook._as_sent({"a": "○ é"}) == '{"a": "○ é"}'
    assert "?" in hook._as_sent("\ud800")  # half a sign can't be sent: no crash


@pytest.mark.parametrize("prefix", ["cmsg", "chan", "session", "user"])
def test_an_id_of_the_app(prefix, model):  # noqa: F811
    ident = f"{prefix}_01" + (TAIL if prefix == "cmsg" else TAIL[:22])
    model[ident] = "PERSON"
    assert goes(NOTE, {"thread_id": ident})
    model[ident + "x"] = "PERSON"
    assert not goes(NOTE, {"thread_id": ident + "x"})


@pytest.mark.parametrize("field,value,kind", [("session_id", "@parent", "PERSON"), ("task_id", "b1x2c3d4e", "PERSON"), ("ref", "ref_12", "ADDRESS")])
def test_a_handle_counts_only_in_its_field(field, value, kind, model):  # noqa: F811
    model[value] = kind
    assert goes(NOTE, {field: value, "say": "go on"})
    assert not goes(NOTE, {"text": f"ask {value} about it"})


def test_the_tab_and_the_click_read_as_one_address(model):  # noqa: F811
    model['1203948571, "coordinate": [512, 304]'] = model['1203948571, "house": [512, 304]'] = "ADDRESS"
    assert goes("mcp__claude-in-chrome__computer", {"action": "left_click", "tabId": 1203948571, "coordinate": [512, 304]})
    assert not goes("mcp__claude-in-chrome__computer", {"tabId": 1203948571, "house": [512, 304]})


def test_a_sender_in_your_own_mail_search_only(model):  # noqa: F811
    assert goes(MAIL, {"query": f"from:{WHO} newer_than:7d"})
    for tool, query in ((MAIL, f"write to {WHO}"), ("WebSearch", f"from:{WHO}"), (NOTE, f"from:{WHO}")):
        assert not goes(tool, {"query": query})
    assert not goes(MAIL, {"query": f"from:{KEY}@lantern-post.com"})
    assert pre(MAIL, {"query": f"from:{WHO} {KEY}"})[0] == "deny"


@pytest.mark.parametrize("word,kind", [("SECRET", "SECRET"), ("Cloakroom", "PERSON"), ("Cloakroom", "SECRET")])
def test_cloakrooms_own_words_are_no_key(word, kind, model):  # noqa: F811
    model[word] = kind
    assert goes(NOTE, {"text": f"the {word} part is done"})


@pytest.mark.parametrize("kind", ["SECRET", "PASSWORD", "ACCOUNT"])
@pytest.mark.parametrize("word", ["lantern", "Lantern", "LANTERN", "sunflower"])
def test_one_plain_word_can_be_a_password_so_it_is_stopped(word, kind, model):  # noqa: F811
    model[word] = kind
    assert not goes(NOTE, {"text": f"use {word} there"})


def test_a_word_with_more_in_it_and_a_name_still_count(model):  # noqa: F811
    model["Lantern7"], model["Mira Holt"] = "SECRET", "PERSON"
    assert not goes(NOTE, {"text": "use Lantern7 there"}) and not goes(NOTE, {"text": "ask Mira Holt"})
    assert pre(NOTE, {"text": f"SECRET {KEY}"})[0] == "deny"


def test_a_recent_time_stamp_and_a_birth_date(model):  # noqa: F811
    now = f"{datetime.date.today().year}-03-04 09:15"
    model[now] = model["1994-03-04 09:15"] = "DATE"
    model["Mira Holt"] = "PERSON"

    def found(text):
        return {f.kind for f in engine.detect(text)[0]}
    assert "DATE" not in found(f"Mira Holt, {now}") and "DATE" in found(f"Mira Holt, born {now}")
    assert "DATE" in found("Mira Holt, 1994-03-04 09:15")


def test_the_time_in_a_page_marker_and_a_phone_number(model):  # noqa: F811
    now, phone, tail = str(int(time.time()) - 5000), "64752" + "38841", "_104233_.ffffffff-ffff-ffff-ffff-ffffffffffff"
    model[now] = model[phone] = "PHONE"
    assert goes("mcp__notes__read", {"cursor": f"notes:{now}{tail}"})
    assert not goes("mcp__notes__read", {"cursor": f"notes:{phone}{tail}"})
    assert not goes(NOTE, {"text": f"call {now}"})


def test_a_line_break_in_json_is_no_letter():
    text = json.dumps("done\nMira said")
    a = text.index("nMira")
    assert engine._pieces(text, a, a + 5, "PERSON") == [(a + 1, a + 5, "PERSON")]
    path = json.dumps("C:\\nMira")  # an escaped backslash, then a real n
    a = path.index("nMira")
    assert engine._pieces(path, a, a + 5, "PERSON") == [(a, a + 5, "PERSON")]


def test_values_that_are_no_private_data():
    assert safe.reason("-rw-r--r--@", "SECRET", False) and safe.reason("drwxr-xr-x", "PERSON", False)
    assert safe.reason("8", "ACCOUNT", False) and not safe.reason("80417733", "ACCOUNT", False)
    assert not safe.reason("-rw-r--r--x9", "SECRET", False)
