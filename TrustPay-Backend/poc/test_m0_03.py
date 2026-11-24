import json
import unittest
from copy import deepcopy
from dataclasses import asdict
from unittest.mock import Mock, call
from unicodedata import normalize

from check_m0_02 import FIXTURE_PATH, MOCK_OUTPUTS, mock_adapter
from m0_contact_graph import RecipientResolution, build_contact_graph
from m0_contacts import (
    AuthenticatedSession,
    ContactLookupResult,
    ContactRegistry,
    ContactToolPort,
    FixtureContactRegistry,
    ReadOnlyContactGateway,
)
from m0_intent import InvalidProposal


def financial_state(fixture: dict) -> dict:
    return {
        "wallets": {session: data["wallets"] for session, data in fixture["sessions"].items()},
        **fixture["initialState"],
    }


class ContactLookupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        self.ready_text = self.fixture["cases"]["M0-TEXT-01"]["input"]["text"]
        self.before = deepcopy(financial_state(self.fixture))
        self.addCleanup(lambda: self.assertEqual(financial_state(self.fixture), self.before))
        self.wire_gateway()

    def wire_gateway(self) -> None:
        # The harness stands in for server authentication and supplies opaque contexts.
        self.contexts = {session: AuthenticatedSession() for session in self.fixture["sessions"]}
        self.registry = Mock(spec=ContactRegistry, wraps=FixtureContactRegistry.from_fixture(self.fixture))
        gateway = ReadOnlyContactGateway(self.registry, {context: key for key, context in self.contexts.items()})
        self.gateway = Mock(spec=ContactToolPort, wraps=gateway)

    def test_m0_scope_01_same_graph_resolves_an_per_session(self) -> None:
        case = self.fixture["cases"]["M0-SCOPE-01"]
        query = case["input"]["displayName"]
        adapter = Mock(wraps=mock_adapter)
        graph = build_contact_graph(adapter, self.gateway)

        for session in case["input"]["sessions"]:
            with self.subTest(session=session):
                self.gateway.reset_mock()
                self.registry.reset_mock()
                response = graph.invoke({"text": self.ready_text}, context=self.contexts[session])

                self.assertEqual(set(response), {"proposal", "resolution"})
                result = response["resolution"]
                self.assertEqual(result.outcome, "CONTACT_RESOLVED")
                self.assertEqual(result.options, ())
                self.assertIsNone(result.question)
                [expected_id] = case["expected"]["contactAliasesBySession"][session]
                self.assertEqual(asdict(result.recipient), {"contact_id": expected_id, "display_name": query})
                amount = response["proposal"].slots["amountVnd"]
                self.assertIs(type(amount), int)
                self.assertEqual(amount, 50000)
                self.gateway.call_tool.assert_called_once_with(self.contexts[session], "find_contacts", {"query": query})
                self.assertEqual(self.registry.mock_calls, [call.contacts_for(session)])

        self.assertEqual(adapter.call_args_list, [call(self.ready_text), call(self.ready_text)])

    def test_m0_scope_02_cross_session_and_absent_names_are_indistinguishable(self) -> None:
        for query in ("Bình", "Không có trong danh bạ"):
            with self.subTest(query=query):
                self.registry.reset_mock()
                result = self.gateway.call_tool(self.contexts["B"], "find_contacts", {"query": query})
                self.assertEqual(result, ContactLookupResult())
                self.assertEqual(self.registry.mock_calls, [call.contacts_for("B")])

    def test_m0_scope_03_missing_or_unregistered_context_is_rejected(self) -> None:
        for context in (None, "A", {"session": "A"}, AuthenticatedSession()):
            with self.subTest(context_type=type(context).__name__):
                result = self.gateway.call_tool(context, "find_contacts", {"query": "An"})
                self.assertEqual(result, ContactLookupResult(error="AUTH_REQUIRED"))
        self.assertEqual(self.registry.mock_calls, [])

    def test_m0_args_01_accepts_only_a_bounded_string_query(self) -> None:
        for args in (
            {"query": "An", "session": "B"},
            {"query": "An", "contactId": "contact-b-an"},
            {"query": "An", "amountVnd": 50000},
            {"query": " \t "},
            {"query": 50000},
            {"query": "A" * 81},
            {},
            ["An"],
        ):
            with self.subTest(args=args):
                result = self.gateway.call_tool(self.contexts["A"], "find_contacts", args)
                self.assertEqual(result, ContactLookupResult(error="INVALID_ARGUMENTS"))
        self.assertEqual(self.registry.mock_calls, [])

    def test_m0_tool_01_only_the_exact_read_tool_name_is_allowed(self) -> None:
        for name in ("execute_payment", "sign_payment", "write_ledger", "Find_Contacts", "find_contacts "):
            with self.subTest(tool=name):
                result = self.gateway.call_tool(self.contexts["A"], name, {"query": "An"})
                self.assertEqual(result, ContactLookupResult(error="TOOL_NOT_ALLOWED"))
        self.assertEqual(self.registry.mock_calls, [])

    def test_m0_text_02_missing_amount_preserves_question_without_lookup(self) -> None:
        text = self.fixture["cases"]["M0-TEXT-02"]["input"]["text"]
        graph = build_contact_graph(mock_adapter, self.gateway)
        response = graph.invoke({"text": text}, context=self.contexts["A"])

        self.assertEqual(set(response), {"proposal"})
        proposal = response["proposal"]
        self.assertEqual(proposal.status, "NEED_CLARIFICATION")
        self.assertEqual(proposal.missingFields, ["amountVnd"])
        self.assertEqual(proposal.clarifyingQuestion, MOCK_OUTPUTS[text]["clarifyingQuestion"])
        self.assertNotIn("amountVnd", proposal.slots)
        self.assertEqual(self.gateway.mock_calls, [])
        self.assertEqual(self.registry.mock_calls, [])

    def test_invalid_proposal_stops_before_gateway(self) -> None:
        ready = MOCK_OUTPUTS[self.ready_text]
        invalid_outputs = (
            "{",
            json.dumps({**ready, "slots": {"recipientName": "An", "amountVnd": "50000"}}),
            json.dumps({**ready, "session": "B"}),
        )
        for index, raw in enumerate(invalid_outputs):
            with self.subTest(case=index):
                graph = build_contact_graph(lambda _: raw, self.gateway)
                with self.assertRaisesRegex(InvalidProposal, "^Invalid intent proposal$"):
                    graph.invoke({"text": self.ready_text}, context=self.contexts["A"])
        self.assertEqual(self.gateway.mock_calls, [])
        self.assertEqual(self.registry.mock_calls, [])

    def test_m0_lookup_01_ambiguous_name_has_options_without_a_selected_recipient(self) -> None:
        original_contacts = self.fixture["sessions"]["A"]["contacts"]
        self.fixture = deepcopy(self.fixture)
        self.fixture["sessions"]["A"]["contacts"].append({"alias": "contact-a-an-other", "displayName": "An"})
        self.wire_gateway()
        graph = build_contact_graph(mock_adapter, self.gateway)
        response = graph.invoke({"text": self.ready_text}, context=self.contexts["A"])

        result = response["resolution"]
        self.assertEqual(result.outcome, "CONTACT_AMBIGUOUS")
        self.assertIsNone(result.recipient)
        self.assertEqual(result.question, "Bạn muốn chọn người nhận nào?")
        self.assertEqual([item.contact_id for item in result.options], ["contact-a-an", "contact-a-an-other"])
        self.assertEqual(len(original_contacts), 2)
        self.gateway.call_tool.assert_called_once_with(self.contexts["A"], "find_contacts", {"query": "An"})
        self.assertEqual(self.registry.mock_calls, [call.contacts_for("A")])

    def test_name_matching_preserves_accents_and_requires_a_full_name(self) -> None:
        decomposed = normalize("NFD", "BÌNH")
        result = self.gateway.call_tool(self.contexts["A"], "find_contacts", {"query": f"  {decomposed}  "})
        self.assertEqual([item.contact_id for item in result.contacts], ["contact-a-binh"])
        for query in ("Binh", "Bì", "An khác"):
            with self.subTest(query=query):
                result = self.gateway.call_tool(self.contexts["A"], "find_contacts", {"query": query})
                self.assertEqual(result, ContactLookupResult())
        self.assertEqual(self.registry.mock_calls, [call.contacts_for("A")] * 4)

    def test_no_match_asks_for_the_name_again(self) -> None:
        ready = MOCK_OUTPUTS[self.ready_text]
        raw = json.dumps({**ready, "slots": {**ready["slots"], "recipientName": "Bình"}})
        graph = build_contact_graph(lambda _: raw, self.gateway)
        response = graph.invoke({"text": self.ready_text}, context=self.contexts["B"])

        self.assertEqual(response["resolution"], RecipientResolution(
            "CONTACT_NOT_FOUND", question="Bạn nhập lại tên người nhận được không?"
        ))
        self.gateway.call_tool.assert_called_once_with(self.contexts["B"], "find_contacts", {"query": "Bình"})
        self.assertEqual(self.registry.mock_calls, [call.contacts_for("B")])

    def test_registry_failure_returns_filtered_error_without_retry(self) -> None:
        self.registry.contacts_for.side_effect = RuntimeError("fixture storage detail")
        graph = build_contact_graph(mock_adapter, self.gateway)
        response = graph.invoke({"text": self.ready_text}, context=self.contexts["A"])

        self.assertEqual(response["resolution"], RecipientResolution("INTERNAL_ERROR"))
        self.gateway.call_tool.assert_called_once_with(self.contexts["A"], "find_contacts", {"query": "An"})
        self.assertEqual(self.registry.mock_calls, [call.contacts_for("A")])

    def test_unscoped_ready_turn_cannot_use_a_session_from_graph_input(self) -> None:
        graph = build_contact_graph(mock_adapter, self.gateway)
        response = graph.invoke({"text": self.ready_text, "session": "A", "context": self.contexts["A"]})

        self.assertEqual(response["resolution"], RecipientResolution("AUTH_REQUIRED"))
        self.gateway.call_tool.assert_called_once_with(None, "find_contacts", {"query": "An"})
        self.assertEqual(self.registry.mock_calls, [])
