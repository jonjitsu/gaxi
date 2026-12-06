"""OpenAPI 3.0 compilation: parameter types, request bodies, responses, and references.

The Gitea 28 bug was an untyped `owner` path parameter: OpenAPI 3 keeps the type
under `schema`, so the compiler read `None`. These tests pin the compiled
capability, not the intermediate fields.
"""

import unittest

from gaxi.capability import Capability, Param
from gaxi.catalog import Catalog
from gaxi.jsonshape import JsonObject
from gaxi.swagger import Description, compile_description
from tests.gaxi import support
from tests.gaxi.fixtures import DOCUMENT, ISSUE
from tests.gaxi.openapi3_fixtures import ISSUE_ID_DESCRIPTION, OPENAPI3_DOCUMENT
from tests.gaxi.openapi3_fixtures import PROJECT as PROJECT_SCHEMA

PROJECTS = "/repos/{owner}/{repo}/projects"
PROJECT = "/repos/{owner}/{repo}/projects/{id}"
COLUMNS = "/repos/{owner}/{repo}/projects/{id}/columns"
MOVE = "/repos/{owner}/{repo}/projects/{id}/issues/{issue_id}/move"


def openapi(paths: JsonObject, **components: object) -> JsonObject:
    raw: JsonObject = {
        "openapi": "3.0.3", "info": {"title": "t", "version": "1"}, "paths": paths,
    }
    if components:
        raw["components"] = components
    return raw


def capability(raw: JsonObject, method: str, path: str) -> Capability:
    capabilities, _ = compile_description(raw)
    return next(cap for cap in capabilities if cap.key == f"{method}:{path}")


def param(cap: Capability, name: str) -> Param:
    return next(p for p in cap.params if p.name == name)


def reason(raw: JsonObject) -> str:
    capabilities, _ = compile_description(raw)
    assert len(capabilities) == 1
    unsupported = capabilities[0].unsupported
    assert unsupported is not None
    return unsupported


class ParameterTypeTest(unittest.TestCase):
    def test_a_path_parameter_reads_its_type_from_the_schema(self) -> None:
        owner = param(capability(OPENAPI3_DOCUMENT, "get", PROJECTS), "owner")
        assert owner.location == "path"
        assert owner.type == "string"
        assert owner.required is True

    def test_no_available_capability_has_an_untyped_parameter(self) -> None:
        catalog = Catalog.from_document(OPENAPI3_DOCUMENT, origin=support.ORIGIN)
        assert sorted(cap.key for cap in catalog.unavailable()) == [
            "post:/markdown/raw",
            "post:/repos/{owner}/{repo}/releases/{id}/assets",
        ]
        for cap in catalog.available():
            for p in cap.params:
                assert p.type is not None, f"{cap.key} {p.name} is untyped"

    def test_a_query_enum_and_default_come_from_the_schema(self) -> None:
        state = param(capability(OPENAPI3_DOCUMENT, "get", PROJECTS), "state")
        assert state.location == "query"
        assert state.type == "string"
        assert state.enum == ["open", "closed", "all"]
        assert state.default == "open"

    def test_an_integer_format_is_metadata_and_the_type_stays_integer(self) -> None:
        page = param(capability(OPENAPI3_DOCUMENT, "get", PROJECTS), "page")
        assert page.type == "integer"
        issue_id = param(capability(OPENAPI3_DOCUMENT, "post", MOVE), "issue_id")
        assert issue_id.type == "integer"
        assert issue_id.location == "path"

    def test_an_array_with_items_under_the_schema_keeps_its_item_type(self) -> None:
        labels = param(capability(OPENAPI3_DOCUMENT, "get", PROJECTS), "labels")
        assert labels.type == "array"
        assert labels.items_type == "integer"

    def test_a_schema_reference_is_resolved_before_its_type_is_read(self) -> None:
        raw = openapi({"/x": {"get": {
            "parameters": [{"name": "limit", "in": "query",
                            "schema": {"$ref": "#/components/schemas/Limit"}}],
            "responses": {},
        }}}, schemas={"Limit": {"type": "integer", "format": "int64", "default": 20}})
        limit = param(capability(raw, "get", "/x"), "limit")
        assert limit.type == "integer"
        assert limit.default == 20

    def test_an_array_whose_items_are_a_reference_keeps_the_item_type(self) -> None:
        raw = openapi({"/x": {"get": {
            "parameters": [{"name": "names", "in": "query", "schema": {
                "type": "array", "items": {"$ref": "#/components/schemas/Name"}}}],
            "responses": {},
        }}}, schemas={"Name": {"type": "string", "enum": ["a", "b"]}})
        names = param(capability(raw, "get", "/x"), "names")
        assert names.items_type == "string"
        assert names.items_enum == ["a", "b"]

    def test_an_unsupported_schema_type_disables_only_its_capability(self) -> None:
        raw = openapi({
            "/x": {"get": {"parameters": [
                {"name": "shape", "in": "query", "schema": {"type": "object"}}],
                "responses": {}}},
            "/y": {"get": {"responses": {}}},
        })
        catalog = Catalog.from_document(raw, origin=support.ORIGIN)
        assert "unsupported parameter type 'object' for shape" in (
            catalog.by_key["get:/x"].unsupported or "")
        assert catalog.by_key["get:/y"].available

    def test_a_schema_without_a_type_is_reported_not_guessed(self) -> None:
        raw = openapi({"/x": {"get": {"parameters": [
            {"name": "any", "in": "query", "schema": {}}], "responses": {}}}})
        assert "unsupported parameter type None for any" in reason(raw)

    def test_cookie_parameters_remain_unsupported(self) -> None:
        raw = openapi({"/x": {"get": {"parameters": [
            {"name": "session", "in": "cookie", "schema": {"type": "string"}}],
            "responses": {}}}})
        assert "unsupported parameter location cookie" in reason(raw)

    def test_an_undeclared_path_parameter_still_disables_the_capability(self) -> None:
        raw = openapi({"/x/{id}": {"get": {"responses": {}}}})
        assert "undeclared path parameter id" in reason(raw)


class RequestBodyTest(unittest.TestCase):
    def test_a_request_body_reference_becomes_the_body_parameter(self) -> None:
        cap = capability(OPENAPI3_DOCUMENT, "post", PROJECTS)
        assert cap.available
        assert cap.body is not None
        assert cap.body.location == "body"
        assert cap.body.name == "body"
        assert cap.body.required is True
        assert cap.body.schema is not None
        assert cap.body.schema["required"] == ["title"]
        assert cap.body.schema["properties"]["board_type"]["enum"] == [0, 1, 2]

    def test_a_body_is_the_only_body_parameter_and_not_a_query(self) -> None:
        cap = capability(OPENAPI3_DOCUMENT, "post", MOVE)
        assert cap.body is not None
        assert cap.params_in("body") == [cap.body]
        assert cap.params_in("query") == []

    def test_the_name_comes_from_x_original_param_name_when_present(self) -> None:
        raw = openapi({"/x": {"post": {
            "requestBody": {"x-originalParamName": "Form", "content": {
                "application/json": {"schema": {"type": "object"}}}},
            "responses": {},
        }}})
        body = capability(raw, "post", "/x").body
        assert body is not None
        assert body.name == "Form"

    def test_an_absent_required_flag_makes_the_body_optional(self) -> None:
        raw = openapi({"/x": {"post": {
            "requestBody": {"content": {"application/json": {"schema": {"type": "object"}}}},
            "responses": {},
        }}})
        body = capability(raw, "post", "/x").body
        assert body is not None
        assert body.name == "body"
        assert body.required is False

    def test_json_is_preferred_over_other_json_like_media_types(self) -> None:
        raw = openapi({"/x": {"post": {
            "requestBody": {"content": {
                "application/merge-patch+json": {"schema": {
                    "type": "object", "properties": {"a": {}}}},
                "application/json": {"schema": {
                    "type": "object", "properties": {"b": {}}}},
            }},
            "responses": {},
        }}})
        body = capability(raw, "post", "/x").body
        assert body is not None
        assert body.schema is not None
        assert list(body.schema["properties"]) == ["b"]

    def test_a_json_suffix_media_type_with_parameters_is_accepted(self) -> None:
        raw = openapi({"/x": {"post": {
            "requestBody": {"content": {
                "application/vnd.gitea+json; charset=utf-8": {"schema": {
                    "type": "object", "properties": {"a": {}}}},
            }},
            "responses": {},
        }}})
        cap = capability(raw, "post", "/x")
        assert cap.available
        assert cap.body is not None
        assert cap.body.schema is not None
        assert list(cap.body.schema["properties"]) == ["a"]

    def test_a_non_json_request_body_disables_only_its_capability(self) -> None:
        catalog = Catalog.from_document(OPENAPI3_DOCUMENT, origin=support.ORIGIN)
        markdown = catalog.by_key["post:/markdown/raw"]
        assert markdown.available is False
        assert markdown.unsupported == "unsupported request body media types text/plain"
        assert catalog.by_key[f"post:{PROJECTS}"].available

    def test_a_multipart_request_body_is_reported_as_unsupported(self) -> None:
        catalog = Catalog.from_document(OPENAPI3_DOCUMENT, origin=support.ORIGIN)
        upload = catalog.by_key["post:/repos/{owner}/{repo}/releases/{id}/assets"]
        assert upload.unsupported == (
            "unsupported request body media types multipart/form-data")

    def test_a_request_body_that_is_not_an_object_is_malformed(self) -> None:
        raw = openapi({"/x": {"post": {"requestBody": "application/json", "responses": {}}}})
        assert reason(raw) == "malformed request body"

    def test_a_request_body_without_content_offers_no_media_types(self) -> None:
        raw = openapi({"/x": {"post": {"requestBody": {"description": "x"}, "responses": {}}}})
        assert reason(raw) == "unsupported request body media types none"

    def test_a_request_body_whose_media_values_are_not_objects_is_unsupported(self) -> None:
        raw = openapi({"/x": {"post": {
            "requestBody": {"content": {"text/plain": "x"}}, "responses": {}}}})
        assert reason(raw) == "unsupported request body media types text/plain"

    def test_consumes_and_produces_come_from_the_media_types(self) -> None:
        cap = capability(OPENAPI3_DOCUMENT, "post", PROJECTS)
        assert cap.consumes == ["application/json"]
        assert cap.produces == ["application/json"]
        move = capability(OPENAPI3_DOCUMENT, "post", MOVE)
        assert move.consumes == ["application/json"]
        assert move.produces == []


class ResponseTest(unittest.TestCase):
    def test_a_collection_response_reference_is_a_collection_of_the_entity(self) -> None:
        spec = capability(OPENAPI3_DOCUMENT, "get", PROJECTS).success_response()
        assert spec is not None
        assert spec.kind == "collection"
        assert spec.entity_ref == "Project"
        assert spec.schema is not None
        assert spec.schema["type"] == "array"

    def test_an_object_response_reference_is_an_object_of_the_entity(self) -> None:
        spec = capability(OPENAPI3_DOCUMENT, "get", PROJECT).success_response()
        assert spec is not None
        assert (spec.kind, spec.entity_ref) == ("object", "Project")

    def test_a_created_response_reference_is_an_object_of_the_entity(self) -> None:
        spec = capability(OPENAPI3_DOCUMENT, "post", PROJECTS).responses[201]
        assert (spec.kind, spec.entity_ref) == ("object", "Project")

    def test_a_nested_collection_names_its_own_entity(self) -> None:
        spec = capability(OPENAPI3_DOCUMENT, "get", COLUMNS).success_response()
        assert spec is not None
        assert (spec.kind, spec.entity_ref) == ("collection", "ProjectColumn")

    def test_a_binary_content_response_is_a_file(self) -> None:
        spec = capability(
            OPENAPI3_DOCUMENT, "get", "/repos/{owner}/{repo}/media/{filepath}",
        ).success_response()
        assert spec is not None
        assert spec.kind == "file"

    def test_a_text_content_response_is_text(self) -> None:
        raw = openapi({"/x": {"get": {"responses": {"200": {"description": "ok", "content": {
            "text/plain": {"schema": {"type": "string"}}}}}}}})
        spec = capability(raw, "get", "/x").success_response()
        assert spec is not None
        assert spec.kind == "text"

    def test_a_response_without_content_is_named_by_its_status(self) -> None:
        cap = capability(OPENAPI3_DOCUMENT, "post", MOVE)
        assert cap.responses[204].kind == "empty"

    def test_a_response_with_content_but_no_schema_is_named_by_its_status(self) -> None:
        raw = openapi({"/x": {"get": {"responses": {"200": {"description": "ok", "content": {
            "application/json": {}}}}}}})
        assert capability(raw, "get", "/x").responses[200].kind == "unknown"

    def test_a_response_whose_media_values_are_not_objects_is_named_by_its_status(self) -> None:
        raw = openapi({"/x": {"get": {"responses": {"200": {"description": "ok", "content": {
            "application/json": None}}}}}})
        cap = capability(raw, "get", "/x")
        assert cap.available
        assert cap.responses[200].kind == "unknown"


class BasePathTest(unittest.TestCase):
    def test_servers_url_sets_the_base_path(self) -> None:
        assert Description(OPENAPI3_DOCUMENT).base_path == "/api/v1"
        catalog = Catalog.from_document(OPENAPI3_DOCUMENT, origin=support.ORIGIN)
        assert catalog.base_path == "/api/v1"

    def test_an_absolute_server_url_contributes_its_path(self) -> None:
        raw = openapi({})
        raw["servers"] = [{"url": "https://gitea.example.com/gitea/api/v1/"}]
        assert Description(raw).base_path == "/gitea/api/v1"

    def test_a_server_without_a_path_leaves_the_root(self) -> None:
        raw = openapi({})
        raw["servers"] = [{"url": "https://gitea.example.com"}]
        assert Description(raw).base_path == "/"
        assert Description(openapi({})).base_path == "/"

    def test_base_path_wins_over_servers_when_both_are_present(self) -> None:
        raw = {**DOCUMENT, "servers": [{"url": "/other"}]}
        assert Description(raw).base_path == "/api/v1"

    def test_a_server_url_that_is_not_a_string_leaves_the_root(self) -> None:
        raw = openapi({})
        raw["servers"] = [{"url": None}]
        assert Description(raw).base_path == "/"


class ReferenceTest(unittest.TestCase):
    def test_an_unresolvable_response_reference_disables_only_its_capability(self) -> None:
        raw = openapi({"/x": {"get": {"responses": {
            "200": {"$ref": "#/components/responses/Missing"}}}}})
        cap = capability(raw, "get", "/x")
        assert cap.unsupported is not None
        assert "unresolvable reference #/components/responses/Missing" in cap.unsupported
        assert cap.produces == []
    def test_parameter_schema_and_response_references_resolve(self) -> None:
        description = Description(OPENAPI3_DOCUMENT)
        owner = description.resolve({"$ref": "#/components/parameters/owner"})
        project = description.resolve({"$ref": "#/components/schemas/Project"})
        empty = description.resolve({"$ref": "#/components/responses/empty"})
        assert isinstance(owner, dict)
        assert owner["name"] == "owner"
        assert isinstance(project, dict)
        assert project["type"] == "object"
        assert isinstance(empty, dict)
        assert empty["description"] == "APIEmpty"


class SchemaPointerTest(unittest.TestCase):
    def test_openapi3_schema_pointer_names_components(self) -> None:
        description = Description(OPENAPI3_DOCUMENT)
        ref = description.schema_ref("Project")
        assert ref == "#/components/schemas/Project"
        assert description.resolve({"$ref": ref}) == PROJECT_SCHEMA

    def test_swagger_two_schema_pointer_names_definitions(self) -> None:
        description = Description(DOCUMENT)
        ref = description.schema_ref("Issue")
        assert ref == "#/definitions/Issue"
        assert description.resolve({"$ref": ref}) == ISSUE


class Swagger2UnchangedTest(unittest.TestCase):
    def test_swagger_two_parameters_still_read_their_top_level_type(self) -> None:
        state = param(capability(DOCUMENT, "get", "/repos/{owner}/{repo}/pulls"), "state")
        assert state.type == "string"
        assert state.enum == ["open", "closed", "all"]

    def test_swagger_two_body_parameters_remain_body_parameters(self) -> None:
        cap = capability(DOCUMENT, "post", "/repos/{owner}/{repo}/issues")
        assert cap.body is not None
        assert cap.body.name == "body"
        assert cap.body.required is False
        assert cap.body.schema is not None
        assert cap.body.schema["properties"]["title"] == {"type": "string"}

    def test_swagger_two_produces_and_consumes_are_unchanged(self) -> None:
        cap = capability(DOCUMENT, "post", "/repos/{owner}/{repo}/issues")
        assert cap.consumes == ["application/json"]
        assert cap.produces == ["application/json"]
        pulls = capability(DOCUMENT, "get", "/repos/{owner}/{repo}/pulls")
        assert pulls.produces == ["application/json"]


class ParameterDescriptionTest(unittest.TestCase):
    def test_an_openapi3_path_parameter_keeps_its_own_description(self) -> None:
        issue_id = param(capability(OPENAPI3_DOCUMENT, "post", MOVE), "issue_id")
        assert issue_id.description == ISSUE_ID_DESCRIPTION

    def test_a_swagger_two_parameter_keeps_its_description(self) -> None:
        index = param(capability(DOCUMENT, "get", "/repos/{owner}/{repo}/issues/{index}"),
                      "index")
        assert index.description == "Issue number within the repository."

    def test_a_parameter_without_any_description_is_empty(self) -> None:
        page = param(capability(DOCUMENT, "get", "/repos/{owner}/{repo}/pulls"), "page")
        assert page.description == ""

    def test_an_openapi3_parameter_falls_back_to_its_schema_description(self) -> None:
        raw = openapi({"/x/{id}": {"get": {"parameters": [
            {"name": "id", "in": "path", "required": True,
             "schema": {"type": "integer", "description": "Schema text."}}],
            "responses": {}}}})
        assert param(capability(raw, "get", "/x/{id}"), "id").description == "Schema text."

    def test_a_parameter_description_wins_over_its_schema_description(self) -> None:
        raw = openapi({"/x/{id}": {"get": {"parameters": [
            {"name": "id", "in": "path", "required": True, "description": "Own text.",
             "schema": {"type": "integer", "description": "Schema text."}}],
            "responses": {}}}})
        assert param(capability(raw, "get", "/x/{id}"), "id").description == "Own text."

    def test_a_schema_reference_supplies_the_fallback_description(self) -> None:
        raw = openapi({"/x": {"get": {"parameters": [
            {"name": "limit", "in": "query",
             "schema": {"$ref": "#/components/schemas/Limit"}}],
            "responses": {}}}}, schemas={"Limit": {"type": "integer",
                                                   "description": "Page size."}})
        assert param(capability(raw, "get", "/x"), "limit").description == "Page size."

    def test_a_swagger_two_body_parameter_keeps_its_description(self) -> None:
        raw: JsonObject = {"swagger": "2.0", "info": {"title": "t", "version": "1"},
                           "paths": {"/x": {"post": {"parameters": [
                               {"name": "body", "in": "body", "description": "The option.",
                                "schema": {"type": "object"}}],
                               "responses": {}}}}}
        body = capability(raw, "post", "/x").body
        assert body is not None
        assert body.description == "The option."

    def test_a_request_body_falls_back_to_its_schema_description(self) -> None:
        raw = openapi({"/x": {"post": {
            "requestBody": {"content": {"application/json": {
                "schema": {"type": "object", "description": "Body text."}}}},
            "responses": {}}}})
        body = capability(raw, "post", "/x").body
        assert body is not None
        assert body.description == "Body text."

    def test_a_request_body_keeps_its_own_description(self) -> None:
        raw = openapi({"/x": {"post": {
            "requestBody": {"description": "Own body.", "content": {"application/json": {
                "schema": {"type": "object", "description": "Body text."}}}},
            "responses": {}}}})
        body = capability(raw, "post", "/x").body
        assert body is not None
        assert body.description == "Own body."
