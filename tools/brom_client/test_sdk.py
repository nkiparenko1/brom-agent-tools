import unittest
import json
from decimal import Decimal
from unittest.mock import Mock
from uuid import UUID

from brom_client.sdk import BromError, Reference, SpecialValue, encode, execute_query, parse_params
from brom_client.diagnostics import classify, require_operation
from zeep.exceptions import Fault
from brom_client.transport import pack, unpack
from brom_client.results import bounded_preview


class ReadAdmissionTests(unittest.TestCase):
    def test_missing_optional_wsdl_operation_is_structured(self):
        client = Mock()
        del client.SoapКлиент.service.GetExtensions
        with self.assertRaises(BromError) as raised:
            require_operation(client, "extensions")
        self.assertEqual(raised.exception.code, "UNSUPPORTED_OPERATION")
        self.assertEqual(client.mock_calls, [])

    def test_guid_and_null_wire_types(self):
        factory = Mock()
        identity = UUID(int=1)
        pack(factory, identity)
        factory.ValueGuid.assert_called_once_with(Value=str(identity))
        values = [type(name, (), {"Value": str(identity)})()
                  for name in ("ValueGuid", "ValueDBNull", "ValueNull")]
        self.assertEqual(list(map(unpack, values)), [identity, SpecialValue.NULL, SpecialValue.UNDEFINED])
        self.assertNotEqual(encode(SpecialValue.NULL), encode(SpecialValue.UNDEFINED))

    def test_fault_category_preserves_code_without_raw_message(self):
        error = classify(Fault("BROM_CALL_FAILED: Поле не найдено secret"), "query")
        self.assertEqual(error.code, "QUERY_FIELD_NOT_FOUND")
        self.assertEqual(error.brom_code, "BROM_CALL_FAILED")
        self.assertFalse(error.retryable)
        self.assertNotIn("secret", str(error))

    def test_preview_budget_counts_utf8_and_envelope(self):
        rows = [{"text": "Я" * 50}] * 2
        summary = bounded_preview(rows, max_rows=2, max_bytes=240)
        payload = json.dumps(summary, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.assertEqual(summary["returned_rows"], 1)
        self.assertTrue(summary["truncated"])
        self.assertFalse(summary["server_limit_applied"])
        self.assertLessEqual(len(payload), 240)

    def test_batch_rejects_second_statement_before_transport(self):
        client = Mock()
        with self.assertRaises(BromError):
            execute_query(client, 'ВЫБРАТЬ "a;b"; УДАЛИТЬ X', batch=True)
        self.assertEqual(client.mock_calls, [])

    def test_batch_preserves_literals_and_comments(self):
        client = Mock()
        text = 'ВЫБРАТЬ "a;b" ПОМЕСТИТЬ ВТ; // УДАЛИТЬ\nВЫБРАТЬ 1'
        execute_query(client, text, batch=True)
        client.ВыполнитьПакетныйЗапрос.assert_called_once_with(text, параметры=None)

    def test_exact_decimal_codec_and_string_escape(self):
        result = parse_params([("price", "num:123456789.0000000001"), ("text", "str:num:1")])
        self.assertEqual(encode(result["price"])["value"], "123456789.0000000001")
        self.assertEqual(result["text"], "num:1")

    def test_transport_preserves_decimal_on_both_sides(self):
        factory = Mock()
        number = Decimal("123456789.0000000001")
        pack(factory, number)
        factory.ValueNumber.assert_called_once_with(Value=number)
        response = type("ValueNumber", (), {"Value": number})()
        self.assertEqual(unpack(response), number)

    def test_reference_json_and_soap_keep_identity(self):
        reference = Reference("Документ.ЗаказКлиента", UUID(int=1), "Заказ")
        restored = Reference.from_json(encode(reference))
        factory = Mock()
        pack(factory, restored)
        factory.ValueObjectRef.assert_called_once_with(Type=reference.type, Value=str(reference.identity))
        self.assertEqual(restored.presentation, reference.presentation)


if __name__ == "__main__":
    unittest.main()
