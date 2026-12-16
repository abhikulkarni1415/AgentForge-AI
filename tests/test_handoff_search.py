from conftest import make_config

from agentforge.ledger import STOP_WORDS, _meaningful


def _ledger(tmp_path):
    _, led = make_config(tmp_path)
    return led


def _ids(rows):
    return [r["task_id"] for r in rows]


def test_meaningful_drops_stop_words_short_words_and_duplicates():
    assert _meaningful("Fix the parser, add a parser test for CSV") == ["parser", "test", "csv"]
    assert {"task", "objective", "files", "gates", "merge"} <= STOP_WORDS


def test_stop_word_overlap_alone_is_not_relevant(tmp_path):
    led = _ledger(tmp_path)
    led.add_handoff(
        "old", "abc", ["docs/readme.md"], "Task old (coding, risk low): completed. Update the review gates."
    )
    assert led.relevant_handoffs("Update review gates for the task", ["src/**"]) == []


def test_one_shared_term_is_not_enough_two_are(tmp_path):
    led = _ledger(tmp_path)
    led.add_handoff("one", "a", ["lib/x.py"], "Rewrote the tokenizer.")
    led.add_handoff("two", "b", ["lib/y.py"], "Rewrote the tokenizer and the lexer tables.")
    assert _ids(led.relevant_handoffs("Speed up tokenizer lexer", ["app/**"])) == ["two"]


def test_scope_path_match_is_relevant_even_with_one_term(tmp_path):
    led = _ledger(tmp_path)
    led.add_handoff("near", "a", ["src/billing/invoice.py"], "Rounded invoice totals.")
    led.add_handoff("far", "b", ["web/invoice.ts"], "Styled the invoice page.")
    assert _ids(led.relevant_handoffs("Invoice tax lines", ["src/billing/**"])) == ["near"]


def test_scope_matches_multirepo_paths_and_directory_prefixes(tmp_path):
    led = _ledger(tmp_path)
    led.add_handoff("mr", "a", ["api:src/billing/invoice.py"], "Rounded invoice totals.")
    assert _ids(led.relevant_handoffs("Invoice tax", ["src/billing"])) == ["mr"]


def test_catch_all_scope_does_not_count_as_a_match(tmp_path):
    led = _ledger(tmp_path)
    led.add_handoff("any", "a", ["src/a.py"], "Rewrote the tokenizer.")
    assert led.relevant_handoffs("Speed up tokenizer", ["**"]) == []
    assert led.relevant_handoffs("Speed up tokenizer", ["*", "**/*", "./"]) == []


def test_rank_threshold_drops_a_weak_tail(tmp_path):
    led = _ledger(tmp_path)
    for i in range(6):  # unrelated history, so bm25 term weights are realistic
        led.add_handoff(f"other{i}", "z", [f"docs/n{i}.md"], f"Documented module {i} options.")
    strong = "cache eviction policy for the cache layer: cache eviction, cache keys, eviction order"
    led.add_handoff("strong", "a", ["lib/c.py"], strong)
    filler = " ".join(f"word{i}" for i in range(300))
    led.add_handoff("weak", "b", ["lib/d.py"], f"{filler} cache {filler} eviction {filler}")
    assert _ids(led.relevant_handoffs("cache eviction", [])) == ["strong"]


def test_exclude_and_limit(tmp_path):
    led = _ledger(tmp_path)
    for i in range(5):
        led.add_handoff(f"t{i}", "a", ["src/m.py"], "Changed the scheduler queue.")
    rows = led.relevant_handoffs("scheduler queue", ["src/**"], exclude="t0", limit=3)
    assert len(rows) == 3 and "t0" not in _ids(rows)


def test_user_search_stays_lenient(tmp_path):
    led = _ledger(tmp_path)
    led.add_handoff("one", "a", ["lib/x.py"], "Rewrote the tokenizer. Awaiting human merge.")
    assert _ids(led.search_handoffs("tokenizer")) == ["one"]
    # every word is a stop word: fall back to the raw words so a person still gets an answer
    assert _ids(led.search_handoffs("human merge")) == ["one"]
    assert led.search_handoffs("a b") == []
