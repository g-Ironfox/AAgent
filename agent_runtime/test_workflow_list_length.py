"""List length validates typed inputs and produces a numeric workflow output."""
import copy
import json
import unittest

from workflow_contract import data_ports_for_node, data_type_for_port
from test_support import run_scheduled_workflow
from workflow_nodes import propagate_workflow_output, workflow_list_length
from workflow_parser import parse_workflow
from workflow_structs import validate_struct_definitions
from workflow_validator import WorkflowValidationError, _validate_workflow_schema, validate_workflow


TASK = {"id": "task", "name": "Task", "color": "#123456", "list_color": "#654321",
        "fields": [{"name": "name", "type": "String", "required": True}]}


def fixture(value_type="List<String>"):
    struct = value_type == "list-struct:task"
    input_type = "String" if struct else value_type
    workflow = {
        "schema_version": "2.0", "name": "list_length", "metadata": {"structs": [TASK]},
        "input_ports": [{"name": "items", "type": input_type}],
        "output_ports": [{"name": "length", "type": "Int"}],
        "nodes": [
            {"id": "input", "type": "input", "workflowPorts": [
                {"id": "workflow:items", "name": "items", "type": input_type}]},
            {"id": "length", "type": "list_length", "arguments": {"value_type": value_type}},
            {"id": "output", "type": "output", "workflowPorts": [
                {"id": "workflow:length", "name": "length", "type": "Int"}]},
        ], "connections": [],
    }
    source, port = "input", "workflow:items"
    if struct:
        workflow["nodes"].insert(1, {"id": "decode", "type": "json_to_struct",
            "arguments": {"value_type": value_type}, "dataInputPorts": ["content-in"]})
        workflow["connections"].extend([
            {"id": "decode-control", "fromId": "input", "fromPortId": "control-out",
             "toId": "decode", "toPortId": "control-in", "type": "control"},
            {"id": "decode-data", "fromId": "input", "fromPortId": "workflow:items",
             "toId": "decode", "toPortId": "content-in", "type": "String"},
        ])
        source, port = "decode", "value-out"
    workflow["connections"].extend([
        {"id": "length-control", "fromId": source, "fromPortId": "control-out",
         "toId": "length", "toPortId": "control-in", "type": "control"},
        {"id": "length-data", "fromId": source, "fromPortId": port,
         "toId": "length", "toPortId": "list-in", "type": value_type},
        {"id": "output-control", "fromId": "length", "fromPortId": "control-out",
         "toId": "output", "toPortId": "control-in", "type": "control"},
        {"id": "output-data", "fromId": "length", "fromPortId": "length-out",
         "toId": "output", "toPortId": "workflow:length", "type": "Int"},
    ])
    return workflow


class WorkflowListLengthTest(unittest.TestCase):
    def test_legacy_collection_type_ids_are_rejected(self):
        for value_type in ("list-string", "map-string", "list-int"):
            with self.subTest(value_type=value_type):
                workflow = fixture()
                workflow["input_ports"][0]["type"] = value_type
                workflow["nodes"][0]["workflowPorts"][0]["type"] = value_type
                workflow["nodes"][1]["arguments"]["value_type"] = value_type
                next(edge for edge in workflow["connections"] if edge["id"] == "length-data")["type"] = value_type
                with self.assertRaises(WorkflowValidationError):
                    validate_workflow(workflow)

    def test_all_supported_list_types_execute_and_preserve_the_input(self):
        samples = {
            "List<String>": ["first", "", "first"],
            "List<Int>": [0, -2, 3],
            "list-struct:task": [{"name": "one"}, {"name": "two"}],
        }
        for value_type, values in samples.items():
            workflow = fixture(value_type)
            validate_workflow(workflow)
            for value in ([], values[:1], values):
                with self.subTest(value_type=value_type, value=value):
                    original = copy.deepcopy(value)
                    graph = parse_workflow(workflow)
                    payload = json.dumps(value) if value_type.startswith("list-struct:") else value
                    propagate_workflow_output(graph, graph[0], "workflow:items", payload)
                    output = run_scheduled_workflow(graph, 0)
                    self.assertEqual(output, {"length": len(value)})
                    self.assertIs(type(output["length"]), int)
                    self.assertEqual(value, original)
                    length = next(node for node in graph if node["id"] == "length")
                    self.assertEqual(length["data_inputs"]["list-in"][2], original)

    def test_missing_nonlist_and_mismatched_elements_do_not_produce_an_output(self):
        for value_type, value in (
            ("List<String>", None), ("List<String>", "abc"), ("List<String>", {"a": "b"}),
            ("List<String>", 3), ("List<String>", True), ("List<String>", [1]),
            ("List<Int>", [True]), ("List<Int>", [1.5]), ("List<Int>", ["1"]),
            ("List<String>", ["ok", None]), ("list-message", ["text"]),
            ("list-message", [{"role": "wrong", "string": "text"}]),
            ("list-struct:task", [{}]), ("list-struct:task", [{"name": 1}]),
            ("list-struct:task", [{"name": "ok", "extra": "invalid"}]),
        ):
            with self.subTest(value_type=value_type, value=value):
                node = {"id": "length", "type": "list_length", "arguments": {"value_type": value_type},
                        "_struct_definitions": validate_struct_definitions([TASK]),
                        "data_inputs": {"list-in": [None, None, value]},
                        "data_outputs": {"length-out": [[1, "length"]]}, "successors": {"next": 1}}
                graph = [node, {"data_inputs": {"length": [0, "length-out", None]}}]
                with self.assertRaises(ValueError):
                    workflow_list_length(0, graph)
                self.assertIsNone(graph[1]["data_inputs"]["length"][2])

    def test_type_configuration_is_required_and_only_declared_lists_are_accepted(self):
        for arguments in ({}, {"value_type": "Int"}, {"value_type": "String"},
                          {"value_type": "list-struct:missing"},
                          {"value_type": None}, {"value_type": "List<String>", "position": "end"}):
            with self.subTest(arguments=arguments):
                workflow = fixture()
                workflow["nodes"][1]["arguments"] = arguments
                with self.assertRaises(WorkflowValidationError):
                    validate_workflow(workflow)
        workflow = fixture()
        del workflow["nodes"][1]["arguments"]
        with self.assertRaises(WorkflowValidationError):
            _validate_workflow_schema(workflow)

    def test_input_and_output_edge_types_must_match_the_port_contract(self):
        for edge_id, edge_type in (("length-data", "message"), ("output-data", "String")):
            with self.subTest(edge_id=edge_id):
                workflow = fixture()
                next(edge for edge in workflow["connections"] if edge["id"] == edge_id)["type"] = edge_type
                with self.assertRaises(WorkflowValidationError):
                    validate_workflow(workflow)

    def test_data_ports_are_fixed_and_report_the_configured_list_type(self):
        for value_type in ("List<String>", "List<Int>", "list-struct:task"):
            node = {"type": "list_length", "arguments": {"value_type": value_type}}
            self.assertEqual(data_ports_for_node(node, [], []), ({"list-in"}, {"length-out"}))
            self.assertEqual(data_type_for_port(node, "list-in"), value_type)
            self.assertEqual(data_type_for_port(node, "length-out"), "Int")
            self.assertIsNone(data_type_for_port(node, "unknown"))
