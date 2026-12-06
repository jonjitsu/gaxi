"""A small OpenAPI 3.0 document shaped like the Gitea 28 description.

Gitea 28 moves parameter types under `schema`, sends request bodies as
`requestBody` with `$ref` schemas, points responses at `#/components/responses`,
and names the API base path in `servers`. Only the constructs the compiler
supports are modelled here.
"""

from __future__ import annotations

from tests.gaxi.fixtures import ISSUE, PULL_REQUEST

PROJECT = {
    "type": "object",
    "properties": {
        "id": {"type": "integer", "format": "int64"},
        "title": {"type": "string"},
        "state": {"type": "string"},
    },
}

PROJECT_COLUMN = {
    "type": "object",
    "properties": {"id": {"type": "integer"}, "title": {"type": "string"}},
}

OWNER = {"name": "owner", "in": "path", "required": True, "schema": {"type": "string"}}
REPO = {"name": "repo", "in": "path", "required": True, "schema": {"type": "string"}}


def _path_id(name: str = "id", description: str = "") -> dict[str, object]:
    param: dict[str, object] = {"name": name, "in": "path", "required": True,
                                "schema": {"type": "integer", "format": "int64"}}
    if description:
        param["description"] = description
    return param


ISSUE_ID_DESCRIPTION = "Internal id of the issue."
INDEX_DESCRIPTION = "Issue number within the repository."


def _json_body(schema: str, *, required: bool = True) -> dict[str, object]:
    return {
        "required": required,
        "x-originalParamName": "body",
        "content": {"application/json": {"schema": {"$ref": f"#/components/schemas/{schema}"}}},
    }


OPENAPI3_DOCUMENT: dict[str, object] = {
    "openapi": "3.0.3",
    "info": {"title": "Gitea API", "version": "1.28.4"},
    "servers": [{"url": "/api/v1"}],
    "paths": {
        "/repos/{owner}/{repo}/projects": {
            "get": {
                "operationId": "repoListProjects",
                "summary": "List a repository's projects",
                "parameters": [
                    {"$ref": "#/components/parameters/owner"},
                    {"$ref": "#/components/parameters/repo"},
                    {"name": "state", "in": "query", "schema": {
                        "type": "string", "enum": ["open", "closed", "all"],
                        "default": "open"}},
                    {"name": "page", "in": "query", "schema": {
                        "type": "integer", "format": "int32"}},
                    {"name": "labels", "in": "query", "schema": {
                        "type": "array", "items": {"type": "integer"}}},
                ],
                "responses": {"200": {"$ref": "#/components/responses/ProjectList"}},
            },
            "post": {
                "operationId": "repoCreateProject",
                "parameters": [
                    {"$ref": "#/components/parameters/owner"},
                    {"$ref": "#/components/parameters/repo"},
                ],
                "requestBody": _json_body("CreateProjectOption"),
                "responses": {"201": {"$ref": "#/components/responses/Project"}},
            },
        },
        "/repos/{owner}/{repo}/projects/{id}/columns": {
            "get": {
                "operationId": "repoListProjectColumns",
                "parameters": [OWNER, REPO, _path_id()],
                "responses": {"200": {"$ref": "#/components/responses/ProjectColumnList"}},
            },
            "post": {
                "operationId": "repoCreateProjectColumn",
                "parameters": [OWNER, REPO, _path_id()],
                "requestBody": _json_body("CreateProjectColumnOption"),
                "responses": {"201": {"$ref": "#/components/responses/ProjectColumn"}},
            },
        },
        "/repos/{owner}/{repo}/projects/{id}/columns/{column_id}/issues": {
            "get": {
                "operationId": "repoListProjectColumnIssues",
                "parameters": [OWNER, REPO, _path_id(), _path_id("column_id")],
                "responses": {"200": {"$ref": "#/components/responses/IssueList"}},
            },
        },
        "/repos/{owner}/{repo}/projects/{id}/columns/{column_id}/issues/{issue_id}": {
            "post": {
                "operationId": "repoAddProjectColumnIssue",
                "parameters": [OWNER, REPO, _path_id(), _path_id("column_id"),
                               _path_id("issue_id", ISSUE_ID_DESCRIPTION)],
                "responses": {"204": {"$ref": "#/components/responses/empty"}},
            },
            "delete": {
                "operationId": "repoRemoveProjectColumnIssue",
                "parameters": [OWNER, REPO, _path_id(), _path_id("column_id"),
                               _path_id("issue_id", ISSUE_ID_DESCRIPTION)],
                "responses": {"204": {"$ref": "#/components/responses/empty"}},
            },
        },
        "/repos/{owner}/{repo}/projects/{id}/issues/{issue_id}/move": {
            "post": {
                "operationId": "repoMoveProjectIssue",
                "parameters": [OWNER, REPO, _path_id(),
                               _path_id("issue_id", ISSUE_ID_DESCRIPTION)],
                "requestBody": _json_body("MoveProjectIssueOption"),
                "responses": {"204": {"$ref": "#/components/responses/empty"}},
            },
        },
        "/repos/{owner}/{repo}/issues/{index}": {
            "get": {
                "operationId": "issueGetIssue",
                "parameters": [OWNER, REPO, {"name": "index", "in": "path", "required": True,
                                             "description": INDEX_DESCRIPTION,
                                             "schema": {"type": "integer", "format": "int64"}}],
                "responses": {"200": {"$ref": "#/components/responses/Issue"}},
            },
        },
        "/repos/{owner}/{repo}/projects/{id}": {
            "get": {
                "operationId": "repoGetProject",
                "parameters": [OWNER, REPO, _path_id()],
                "responses": {"200": {"$ref": "#/components/responses/Project"}},
            },
        },
        "/markdown/raw": {
            "post": {
                "operationId": "markdownRaw",
                "requestBody": {"content": {"text/plain": {"schema": {"type": "string"}}}},
                "responses": {"200": {"description": "ok", "content": {
                    "text/html": {"schema": {"type": "string"}}}}},
            },
        },
        "/repos/{owner}/{repo}/media/{filepath}": {
            "get": {
                "operationId": "repoGetMedia",
                "parameters": [OWNER, REPO, {"name": "filepath", "in": "path",
                                             "required": True, "schema": {"type": "string"}}],
                "responses": {"200": {"description": "file", "content": {
                    "application/octet-stream": {"schema": {
                        "type": "string", "format": "binary"}}}}},
            },
        },
        "/repos/{owner}/{repo}/releases/{id}/assets": {
            "post": {
                "operationId": "repoCreateReleaseAttachment",
                "parameters": [OWNER, REPO, _path_id()],
                "requestBody": {"content": {"multipart/form-data": {"schema": {
                    "type": "object", "properties": {
                        "attachment": {"type": "string", "format": "binary"}}}}}},
                "responses": {"201": {"$ref": "#/components/responses/Project"}},
            },
        },
    },
    "components": {
        "parameters": {
            "owner": OWNER,
            "repo": REPO,
        },
        "schemas": {
            "Project": PROJECT,
            "ProjectColumn": PROJECT_COLUMN,
            "Issue": ISSUE,
            "PullRequest": PULL_REQUEST,
            "CreateProjectOption": {
                "type": "object",
                "required": ["title"],
                "properties": {
                    "title": {"type": "string"},
                    "board_type": {"type": "integer", "format": "int64", "enum": [0, 1, 2]},
                },
            },
            "CreateProjectColumnOption": {
                "type": "object",
                "required": ["title"],
                "properties": {"title": {"type": "string"}},
            },
            "MoveProjectIssueOption": {
                "type": "object",
                "properties": {"column_id": {
                    "type": "integer", "description": "Column the issue moves to."}},
            },
        },
        "responses": {
            "Project": {"description": "Project", "content": {"application/json": {
                "schema": {"$ref": "#/components/schemas/Project"}}}},
            "ProjectColumn": {"description": "ProjectColumn", "content": {"application/json": {
                "schema": {"$ref": "#/components/schemas/ProjectColumn"}}}},
            "ProjectList": {"description": "ProjectList", "content": {"application/json": {
                "schema": {"type": "array",
                           "items": {"$ref": "#/components/schemas/Project"}}}}},
            "ProjectColumnList": {"description": "ProjectColumnList", "content": {
                "application/json": {"schema": {"type": "array", "items": {
                    "$ref": "#/components/schemas/ProjectColumn"}}}}},
            "Issue": {"description": "Issue", "content": {"application/json": {
                "schema": {"$ref": "#/components/schemas/Issue"}}}},
            "IssueList": {"description": "IssueList", "content": {"application/json": {
                "schema": {"type": "array",
                           "items": {"$ref": "#/components/schemas/Issue"}}}}},
            "empty": {"description": "APIEmpty"},
        },
    },
}
