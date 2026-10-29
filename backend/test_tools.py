"""
Tests for the chatbot backend tool implementations.

Run with:
    cd backend
    uv run pytest test_tools.py -v

Tests cover:
- web_search: placeholder URL filtering, empty results, DDGS errors, good results
- wikipedia_search: 403/network errors, empty extract, good results
- Tool name display mapping
- Iteration cap constant sanity
"""

import pytest
import sys
import os

# Ensure we can import from the parent package
sys.path.insert(0, os.path.dirname(__file__))


# ---------------------------------------------------------------------------
# Unit tests: _is_placeholder_url
# ---------------------------------------------------------------------------
from main import _is_placeholder_url, _format_search_results, PLACEHOLDER_HOSTS


class TestIsPlaceholderUrl:
    def test_example_com_is_placeholder(self):
        assert _is_placeholder_url("https://example.com/page") is True

    def test_example_org_is_placeholder(self):
        assert _is_placeholder_url("http://example.org") is True

    def test_www_example_com_is_placeholder(self):
        assert _is_placeholder_url("https://www.example.com/search") is True

    def test_empty_string_is_placeholder(self):
        assert _is_placeholder_url("") is True

    def test_real_url_is_not_placeholder(self):
        assert _is_placeholder_url("https://en.wikipedia.org/wiki/Dangal") is False

    def test_another_real_url(self):
        assert _is_placeholder_url("https://www.bollywoodhungama.com/box-office/") is False

    def test_koimoi_url(self):
        assert _is_placeholder_url("https://www.koimoi.com/box-office/all-time-grossers/") is False


# ---------------------------------------------------------------------------
# Unit tests: _format_search_results
# ---------------------------------------------------------------------------
class TestFormatSearchResults:
    def test_empty_list_returns_no_results(self):
        assert _format_search_results([]) == "NO_RESULTS"

    def test_single_result_formatted(self):
        results = [{"title": "Dangal", "href": "https://en.wikipedia.org/wiki/Dangal", "body": "A 2016 Bollywood film."}]
        out = _format_search_results(results)
        assert "[1]" in out
        assert "Dangal" in out
        assert "https://en.wikipedia.org/wiki/Dangal" in out
        assert "A 2016 Bollywood film." in out

    def test_multiple_results_numbered(self):
        results = [
            {"title": "Film A", "href": "https://a.com", "body": "Snippet A"},
            {"title": "Film B", "href": "https://b.com", "body": "Snippet B"},
        ]
        out = _format_search_results(results)
        assert "[1]" in out
        assert "[2]" in out

    def test_missing_fields_handled_gracefully(self):
        results = [{}]
        out = _format_search_results(results)
        assert "[1]" in out   # Should not raise


# ---------------------------------------------------------------------------
# Integration tests: web_search tool
# (These make real network calls; mark as integration tests)
# ---------------------------------------------------------------------------
class TestWebSearch:
    """Live DuckDuckGo search tests. Skipped if --no-integration flag is set."""

    def test_returns_real_results_for_valid_query(self):
        """A well-known query should return multiple usable results."""
        from main import web_search
        result = web_search.invoke({"query": "Dangal 2016 Bollywood film Wikipedia"})
        assert "NO_RESULTS" not in result
        assert "SEARCH_ERROR" not in result
        assert "URL:" in result
        assert "Snippet:" in result

    def test_results_contain_no_placeholder_urls(self):
        """All returned URLs must be real, not example.com-style placeholders."""
        from main import web_search
        result = web_search.invoke({"query": "highest grossing Hindi movies box office"})
        # If there are results, no placeholder URLs should appear
        if "NO_RESULTS" not in result and "SEARCH_ERROR" not in result:
            assert "example.com" not in result
            assert "example.org" not in result

    def test_empty_query_does_not_crash(self):
        """A very unusual query should either return NO_RESULTS or valid results, not raise."""
        from main import web_search
        try:
            result = web_search.invoke({"query": "xyzzy_nonexistent_1234567_film_zxcvb"})
            # Accept either NO_RESULTS or actual results (DDG may return related)
            assert isinstance(result, str)
        except Exception as e:
            pytest.fail(f"web_search raised an exception on unusual query: {e}")


# ---------------------------------------------------------------------------
# Unit tests: web_search filtering (with mock)
# ---------------------------------------------------------------------------
class TestWebSearchFiltering:
    def test_placeholder_urls_filtered_out(self, monkeypatch):
        """Results with example.com URLs should be discarded."""
        fake_results = [
            {"title": "Fake", "href": "https://example.com/page", "body": "Some content"},
            {"title": "Real", "href": "https://en.wikipedia.org/wiki/Test", "body": "Real content"},
        ]

        class FakeDDGS:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def text(self, q, max_results=6):
                return iter(fake_results)

        import main as m
        import ddgs
        monkeypatch.setattr(ddgs, "DDGS", FakeDDGS)

        result = m.web_search.invoke({"query": "test"})
        assert "example.com" not in result
        assert "Real" in result

    def test_empty_body_filtered_out(self, monkeypatch):
        """Results with empty snippets should be discarded."""
        fake_results = [
            {"title": "Empty", "href": "https://legit.com/page", "body": ""},
            {"title": "Good", "href": "https://legit2.com/page", "body": "Actual content here"},
        ]

        class FakeDDGS:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def text(self, q, max_results=6):
                return iter(fake_results)

        import main as m
        import ddgs
        monkeypatch.setattr(ddgs, "DDGS", FakeDDGS)

        result = m.web_search.invoke({"query": "test"})
        assert "Empty" not in result
        assert "Actual content here" in result

    def test_all_results_placeholder_returns_no_results(self, monkeypatch):
        """When all results are placeholders, return NO_RESULTS message."""
        fake_results = [
            {"title": "Fake1", "href": "https://example.com/1", "body": "Content 1"},
            {"title": "Fake2", "href": "https://example.org/2", "body": "Content 2"},
        ]

        class FakeDDGS:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def text(self, q, max_results=6):
                return iter(fake_results)

        import main as m
        import ddgs
        monkeypatch.setattr(ddgs, "DDGS", FakeDDGS)

        result = m.web_search.invoke({"query": "test"})
        assert "NO_RESULTS" in result

    def test_ddgs_exception_returns_search_error(self, monkeypatch):
        """If DDGS raises, web_search should return a SEARCH_ERROR string, not raise."""
        class BrokenDDGS:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def text(self, q, max_results=6):
                raise RuntimeError("Network failure")

        import main as m
        import ddgs
        monkeypatch.setattr(ddgs, "DDGS", BrokenDDGS)

        result = m.web_search.invoke({"query": "test"})
        assert "SEARCH_ERROR" in result
        assert "Network failure" in result


# ---------------------------------------------------------------------------
# Unit tests: wikipedia_search (with mock)
# ---------------------------------------------------------------------------
class TestWikipediaSearch:
    def test_network_error_returns_wikipedia_error(self, monkeypatch):
        """If the Wikipedia API is unreachable, return WIKIPEDIA_ERROR."""
        import requests
        import main as m

        def bad_get(*args, **kwargs):
            raise requests.exceptions.ConnectionError("Connection refused")

        monkeypatch.setattr(_requests := __import__("requests"), "get", bad_get)

        # Patch the _requests alias inside main
        import main
        monkeypatch.setattr(main, "_requests", type("FakeRequests", (), {"get": staticmethod(bad_get)})())

        result = m.wikipedia_search.invoke({"query": "Dangal film"})
        assert "WIKIPEDIA_ERROR" in result

    def test_no_hits_returns_no_results(self, monkeypatch):
        """If Wikipedia search returns no hits, return NO_RESULTS."""
        import main as m

        class FakeResp:
            def raise_for_status(self): pass
            def json(self): return {"query": {"search": []}}

        import main
        fake_reqs = type("FakeRequests", (), {"get": staticmethod(lambda *a, **k: FakeResp())})()
        monkeypatch.setattr(main, "_requests", fake_reqs)

        result = m.wikipedia_search.invoke({"query": "xyzzy_nonexistent_page"})
        assert "NO_RESULTS" in result

    def test_empty_extract_returns_no_results(self, monkeypatch):
        """If the article extract is empty, return NO_RESULTS."""
        import main as m

        call_count = [0]

        class FakeResp:
            def raise_for_status(self): pass
            def json(self):
                call_count[0] += 1
                if call_count[0] == 1:
                    return {"query": {"search": [{"title": "Some Page"}]}}
                else:
                    return {"query": {"pages": [{"extract": ""}]}}

        fake_reqs = type("FakeRequests", (), {"get": staticmethod(lambda *a, **k: FakeResp())})()

        import main
        monkeypatch.setattr(main, "_requests", fake_reqs)

        result = m.wikipedia_search.invoke({"query": "test"})
        assert "NO_RESULTS" in result

    def test_good_extract_returned_with_source_url(self, monkeypatch):
        """A successful lookup returns text and a source URL."""
        import main as m

        call_count = [0]

        class FakeResp:
            def raise_for_status(self): pass
            def json(self):
                call_count[0] += 1
                if call_count[0] == 1:
                    return {"query": {"search": [{"title": "Dangal (film)"}]}}
                else:
                    return {
                        "query": {
                            "pages": [{
                                "extract": "Dangal is a 2016 Indian Hindi-language biographical sports drama film directed by Nitesh Tiwari."
                            }]
                        }
                    }

        fake_reqs = type("FakeRequests", (), {"get": staticmethod(lambda *a, **k: FakeResp())})()

        import main
        monkeypatch.setattr(main, "_requests", fake_reqs)

        result = m.wikipedia_search.invoke({"query": "Dangal film"})
        assert "Source: https://en.wikipedia.org/wiki/Dangal_(film)" in result
        assert "Dangal is a 2016" in result


# ---------------------------------------------------------------------------
# Unit tests: iteration cap
# ---------------------------------------------------------------------------
class TestIterationCap:
    def test_max_tool_iterations_positive(self):
        from main import MAX_TOOL_ITERATIONS
        assert MAX_TOOL_ITERATIONS > 0

    def test_max_tool_iterations_reasonable(self):
        """Should be capped at something sensible (<=10) to prevent runaway loops."""
        from main import MAX_TOOL_ITERATIONS
        assert MAX_TOOL_ITERATIONS <= 10


# ---------------------------------------------------------------------------
# Unit tests: tool display names
# ---------------------------------------------------------------------------
class TestToolDisplayNames:
    def test_web_search_display_name(self):
        from main import get_tool_display_name
        assert get_tool_display_name("web_search") == "Web Search"

    def test_wikipedia_search_display_name(self):
        from main import get_tool_display_name
        assert get_tool_display_name("wikipedia_search") == "Wikipedia"

    def test_unknown_tool_returns_name_as_is(self):
        from main import get_tool_display_name
        assert get_tool_display_name("some_future_tool") == "some_future_tool"


# ---------------------------------------------------------------------------
# Ranking / sorting sanity test
# ---------------------------------------------------------------------------
class TestRankingSorting:
    """
    Verify that ranking logic (if we ever parse structured data) sorts numerically.
    This test validates the principle: code sorts, not the LLM.
    """

    def test_sort_movies_by_gross_descending(self):
        movies = [
            {"title": "PK", "gross_crore": 769},
            {"title": "Dangal", "gross_crore": 2023},
            {"title": "Bajrangi Bhaijaan", "gross_crore": 969},
        ]
        sorted_movies = sorted(movies, key=lambda x: x["gross_crore"], reverse=True)
        assert sorted_movies[0]["title"] == "Dangal"
        assert sorted_movies[1]["title"] == "Bajrangi Bhaijaan"
        assert sorted_movies[2]["title"] == "PK"

    def test_sort_is_numeric_not_lexicographic(self):
        """Ensure we don't accidentally sort as strings (e.g. '969' > '2023' lexicographically)."""
        movies = [
            {"title": "Movie A", "gross_crore": 969},
            {"title": "Movie B", "gross_crore": 2023},
        ]
        sorted_movies = sorted(movies, key=lambda x: x["gross_crore"], reverse=True)
        assert sorted_movies[0]["title"] == "Movie B"


# ---------------------------------------------------------------------------
# Unit tests: parse_tool_invocation
# ---------------------------------------------------------------------------
class TestParseToolInvocation:
    def test_parse_phi4_mini_tag(self):
        from main import parse_tool_invocation
        text = '<|tool_call|>{"name":"web_search","parameters":{"query":"top 10 hindi movies"}}'
        name, query = parse_tool_invocation(text)
        assert name == "web_search"
        assert query == "top 10 hindi movies"

    def test_parse_phi4_mini_tag_with_closing(self):
        from main import parse_tool_invocation
        text = '<|tool_call|>{"name":"wikipedia_search","parameters":{"query":"List of highest-grossing Hindi films"}}<|/tool_call|>'
        name, query = parse_tool_invocation(text)
        assert name == "wikipedia_search"
        assert query == "List of highest-grossing Hindi films"

    def test_parse_raw_json_array(self):
        from main import parse_tool_invocation
        text = '[{"name":"web_search","arguments":{"query":"Dangal box office"}}]'
        name, query = parse_tool_invocation(text)
        assert name == "web_search"
        assert query == "Dangal box office"

    def test_parse_json_codeblock(self):
        from main import parse_tool_invocation
        text = '```json\n{"name": "wikipedia_search", "arguments": {"query": "Jawan film"}}\n```'
        name, query = parse_tool_invocation(text)
        assert name == "wikipedia_search"
        assert query == "Jawan film"

    def test_parse_react_function_call(self):
        from main import parse_tool_invocation
        text = 'ACTION: web_search(query: "Pathaan box office collection")'
        name, query = parse_tool_invocation(text)
        assert name == "web_search"
        assert query == "Pathaan box office collection"

    def test_parse_react_multiline(self):
        from main import parse_tool_invocation
        text = "ACTION: wikipedia_search\nQUERY: List of highest-grossing Hindi films"
        name, query = parse_tool_invocation(text)
        assert name == "wikipedia_search"
        assert query == "List of highest-grossing Hindi films"

    def test_parse_normal_markdown_returns_none(self):
        from main import parse_tool_invocation
        text = "Here are the top 10 highest-grossing Hindi movies:\n1. Dangal (₹2,023.81 crore)"
        name, query = parse_tool_invocation(text)
        assert name is None
        assert query is None

    def test_parse_malformed_json_returns_none(self):
        from main import parse_tool_invocation
        text = '<|tool_call|>{"name": broken JSON here'
        name, query = parse_tool_invocation(text)
        assert name is None
        assert query is None

    def test_parse_empty_string_returns_none(self):
        from main import parse_tool_invocation
        name, query = parse_tool_invocation("")
        assert name is None
        assert query is None


# ---------------------------------------------------------------------------
# Unit tests: strip_json_and_tool_tags (raw JSON leakage prevention)
# ---------------------------------------------------------------------------
class TestStripJsonAndToolTags:
    def test_strips_phi4_mini_tag(self):
        from main import strip_json_and_tool_tags
        text = '<|tool_call|>{"name":"web_search","parameters":{"query":"test"}}Here are the results:'
        clean = strip_json_and_tool_tags(text)
        assert "tool_call" not in clean
        assert "web_search" not in clean
        assert "Here are the results:" in clean

    def test_strips_raw_json_array(self):
        from main import strip_json_and_tool_tags
        text = '[{"name":"web_search","arguments":{"query":"test"}}]\n\nBased on search results, here is the answer.'
        clean = strip_json_and_tool_tags(text)
        assert "web_search" not in clean
        assert "arguments" not in clean
        assert "Based on search results, here is the answer." in clean

    def test_strips_action_and_query_lines(self):
        from main import strip_json_and_tool_tags
        text = "ACTION: web_search\nQUERY: top movies\n\n1. Dangal (₹2,023.81 crore)"
        clean = strip_json_and_tool_tags(text)
        assert "ACTION:" not in clean
        assert "QUERY:" not in clean
        assert "1. Dangal" in clean

    def test_preserves_clean_markdown(self):
        from main import strip_json_and_tool_tags
        markdown = "## Top 10 Hindi Movies\n\n- **Dangal** (2016) - ₹2,023.81 crore\n- **Jawan** (2023) - ₹1,148.32 crore\n\nSource: [Wikipedia](https://en.wikipedia.org)"
        clean = strip_json_and_tool_tags(markdown)
        assert clean == markdown


# ---------------------------------------------------------------------------
# Unit tests: Gross Figure Parsing & Wikipedia Table Extraction
# ---------------------------------------------------------------------------
class TestGrossParsingAndWikipediaTables:
    def test_parse_crore_with_rupee(self):
        from main import parse_gross_figure
        assert parse_gross_figure("₹2,023.81 crore") == 2023.81

    def test_parse_crore_simple(self):
        from main import parse_gross_figure
        assert parse_gross_figure("918 crore") == 918.0

    def test_parse_crore_with_brackets(self):
        from main import parse_gross_figure
        assert parse_gross_figure("₹874 Crore [c]") == 874.0

    def test_parse_invalid_gross_returns_zero(self):
        from main import parse_gross_figure
        assert parse_gross_figure("N/A") == 0.0

    def test_wikipedia_table_parsed_and_sorted(self, monkeypatch):
        """Mock Wikipedia parse API with a wikitable and verify numerical descending sort."""
        import main as m

        mock_html = """
        <table class="wikitable">
            <tr><th>Rank</th><th>Film</th><th>Worldwide gross</th><th>Year</th></tr>
            <tr><td>1</td><td>Movie A</td><td>₹918 crore</td><td>2015</td></tr>
            <tr><td>2</td><td>Movie B</td><td>₹2,023.81 crore</td><td>2016</td></tr>
            <tr><td>3</td><td>Movie C</td><td>₹1,148.32 crore</td><td>2023</td></tr>
        </table>
        """

        call_step = [0]

        class FakeSearchResp:
            status_code = 200
            def raise_for_status(self): pass
            def json(self):
                return {"query": {"search": [{"title": "List of highest-grossing Hindi films"}]}}

        class FakeParseResp:
            status_code = 200
            def raise_for_status(self): pass
            def json(self):
                return {"parse": {"text": {"*": mock_html}}}

        def fake_get(url, params=None, **kwargs):
            if params and params.get("action") == "query":
                return FakeSearchResp()
            elif params and params.get("action") == "parse":
                return FakeParseResp()
            return FakeSearchResp()

        import main
        monkeypatch.setattr(main, "_requests", type("FakeRequests", (), {"get": staticmethod(fake_get)})())

        result = m.wikipedia_search.invoke({"query": "List of highest-grossing Hindi films"})
        assert "Structured Ranking Table" in result
        assert "Source: https://en.wikipedia.org/wiki/List_of_highest-grossing_Hindi_films" in result

        # Check numeric sort: 2023.81 (Movie B) must appear before 1148.32 (Movie C) and 918 (Movie A)
        pos_b = result.find("Movie B")
        pos_c = result.find("Movie C")
        pos_a = result.find("Movie A")
        assert pos_b < pos_c < pos_a

    def test_wikipedia_table_fallback_to_extract(self, monkeypatch):
        """When no wikitable with gross data is present, fall back to text extract."""
        import main as m

        class FakeSearchResp:
            status_code = 200
            def raise_for_status(self): pass
            def json(self):
                return {"query": {"search": [{"title": "Dangal (film)"}]}}

        class FakeParseResp:
            status_code = 200
            def raise_for_status(self): pass
            def json(self):
                return {"parse": {"text": {"*": "<p>No tables here.</p>"}}}

        class FakeExtractResp:
            status_code = 200
            def raise_for_status(self): pass
            def json(self):
                return {"query": {"pages": [{"extract": "Dangal is a biographical sports drama film."}]}}

        def fake_get(url, params=None, **kwargs):
            if params:
                action = params.get("action")
                prop = params.get("prop")
                if action == "query" and params.get("list") == "search":
                    return FakeSearchResp()
                elif action == "parse":
                    return FakeParseResp()
                elif action == "query" and prop == "extracts":
                    return FakeExtractResp()
            return FakeSearchResp()

        import main
        monkeypatch.setattr(main, "_requests", type("FakeRequests", (), {"get": staticmethod(fake_get)})())

        result = m.wikipedia_search.invoke({"query": "Dangal film"})
        assert "Source: https://en.wikipedia.org/wiki/Dangal_(film)" in result
        assert "Dangal is a biographical sports drama" in result

