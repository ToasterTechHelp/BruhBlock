from bruhblock.core.addresses import alias_for, parse_domains, suggest_own_domains

ME = "me@gmail.com"
OWN = ("example.net",)


def test_custom_alias_wins_over_gmail_address():
    assert alias_for([ME, "shop@example.net"], ME, OWN) == "shop@example.net"


def test_gmail_address_when_no_alias():
    assert alias_for([ME], ME, OWN) == ME


def test_unknown_when_none_of_your_addresses():
    assert alias_for(["list@lists.example.org"], ME, OWN) == ""


def test_subdomain_of_own_domain_counts():
    assert alias_for([ME, "x@mail.example.net"], ME, OWN) == "x@mail.example.net"


def test_several_aliases_pick_first_alphabetically():
    assert alias_for([ME, "zed@example.net", "amy@example.net"], ME, OWN) == "amy@example.net"


def test_works_without_account_or_domains():
    assert alias_for(["shop@example.net"], "", ()) == ""
    assert alias_for(["shop@example.net"], "", OWN) == "shop@example.net"


def test_parse_domains():
    assert parse_domains(" Example.net, @other.org\nbad x@y.com ") == ("example.net", "other.org")


def test_suggest_finds_catch_all_domain():
    lists = [[ME, f"shop{i}@example.net"] for i in range(6)]
    lists += [[ME, "list@lists.example.org"]] * 50  # one name only: a mailing list
    lists += [[ME] + [f"p{i}@school.example.edu" for i in range(10)]]  # group email: ignored
    assert suggest_own_domains(lists, ME) == ["example.net"]


def test_owner_problem():
    from bruhblock.core.addresses import owner_problem

    cache = [[ME, "shop@example.net"], [ME], [ME, "x@example.net"]]
    assert owner_problem(ME, None, cache) is None  # first connect, cache addressed to it
    assert owner_problem("other@gmail.com", None, cache)  # cache isn't theirs
    assert owner_problem("other@gmail.com", None, []) is None  # empty cache: anyone
    assert owner_problem(ME, ME, cache) is None
    assert owner_problem("other@gmail.com", ME, [])  # a stored account always wins
