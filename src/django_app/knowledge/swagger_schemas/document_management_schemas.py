from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, OpenApiResponse
from rest_framework import serializers
from tables.swagger_schemas.common_schemas import (
    INTERNAL_SERVER_ERROR_500_RESPONSE,
    PAGE_PARAMETERS,
    UNAUTHORIZED_401_RESPONSE,
    error_example,
    paged_object_serializer,
)

from knowledge.exceptions import (
    NothingToImportException,
    StorageImportLimitExceededException,
    UploadRejectedException,
)
from knowledge.serializers.knowledge_serializers import (
    DocumentContentUpdateSerializer,
    DocumentDetailSerializer,
    DocumentListSerializer,
    DocumentTextSerializer,
    ImportFromStorageResponseSerializer,
    ImportFromStorageSerializer,
)

DOCUMENTS_LIST_GET = {
    "summary": "List all documents or filter by collection ID",
    "description": "List all documents or filter by collection ID, one page at a time.",
    "parameters": [
        *PAGE_PARAMETERS,
        OpenApiParameter(
            name="collection_id", type=int, description="Only the documents of this collection."
        ),
    ],
    "responses": {
        200: DocumentListSerializer(many=True),
        400: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Invalid collection_id parameter.",
            examples=[
                OpenApiExample(
                    name="Invalid collection_id",
                    value=error_example(
                        "error", "Invalid collection_id: 'abc'. Must be a valid integer."
                    ),
                    response_only=True,
                    status_codes=["400"],
                )
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Collection not found.",
            examples=[
                OpenApiExample(
                    name="Collection not found",
                    value=error_example("not_found", "Not found.", status_code=404),
                    response_only=True,
                    status_codes=["404"],
                )
            ],
        ),
    },
}

DOCUMENTS_CONTENT_GET = {
    "summary": "Get the text of a document for editing",
    "description": (
        "Return a `txt`, `md`, `csv`, `json` or `html` document with its current text and "
        "the `content_hash` of that same text, to send back when saving."
    ),
    "responses": {
        200: DocumentTextSerializer(),
        400: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="Not an editable document, or the file is not UTF-8 text.",
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="No such document, or its file is missing from storage.",
        ),
    },
}

DOCUMENTS_CONTENT_PUT = {
    "summary": "Replace the text of a document",
    "description": (
        "Replace the content of a `txt`, `md`, `csv`, `json` or `html` document with the "
        "UTF-8 text sent as `file`, and mark the RAGs that indexed it outdated. "
        "`content_hash` is the version the editor opened; `scope` decides whether "
        "documents of other collections that use the same file change too. Text equal to "
        "the current content changes nothing."
    ),
    "request": {"multipart/form-data": DocumentContentUpdateSerializer},
    "responses": {
        200: DocumentDetailSerializer(),
        400: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="Not an editable document, not UTF-8 text, invalid JSON or too large.",
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="No such document, or its file is missing from storage.",
        ),
        409: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description=(
                "`content_hash_conflict`: the document changed after the editor opened; "
                "`document_indexing_in_progress`: a document the edit reaches is being indexed."
            ),
        ),
    },
}

DOCUMENTS_RETRIEVE_GET = {
    "summary": "Retrieve a single document by ID",
    "description": "Retrieve a single document by ID",
    "responses": {
        200: DocumentDetailSerializer(),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Document not found.",
            examples=[
                OpenApiExample(
                    name="Document not found",
                    value=error_example("not_found", "Not found.", status_code=404),
                    response_only=True,
                    status_codes=["404"],
                )
            ],
        ),
    },
}

DOCUMENTS_DESTROY_DELETE = {
    "summary": "Delete a single document",
    "description": "Delete a single document",
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Document deleted successfully.",
            examples=[
                OpenApiExample(
                    name="Deleted",
                    value={
                        "message": "Document deleted successfully",
                        "document_id": 1,
                        "file_name": "report.pdf",
                    },
                    response_only=True,
                    status_codes=["200"],
                )
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Document not found.",
            examples=[
                OpenApiExample(
                    name="Document not found",
                    value=error_example("not_found", "Not found.", status_code=404),
                    response_only=True,
                    status_codes=["404"],
                )
            ],
        ),
        500: INTERNAL_SERVER_ERROR_500_RESPONSE,
    },
}

DOCUMENTS_UPLOAD_POST = {
    "summary": "Upload one or multiple files to a collection",
    "description": "Upload one or multiple files to a collection",
    "responses": {
        201: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Documents uploaded successfully.",
            examples=[
                OpenApiExample(
                    name="Uploaded",
                    value={
                        "message": "Successfully uploaded 2 file(s)",
                        "documents": [
                            {
                                "document_id": 1,
                                "file_name": "report.pdf",
                                "file_type": "pdf",
                                "file_size": 204800,
                                "source_collection": 3,
                            },
                            {
                                "document_id": 2,
                                "file_name": "notes.docx",
                                "file_type": "docx",
                                "file_size": 51200,
                                "source_collection": 3,
                            },
                        ],
                    },
                    response_only=True,
                    status_codes=["201"],
                )
            ],
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Validation error — invalid file type, size exceeded, or no files provided.",
            examples=[
                OpenApiExample(
                    name="Validation error",
                    value=error_example(
                        "upload_rejected",
                        "[0] File 'notes.exe' has invalid type '.exe'. Allowed types: pdf, csv, docx, txt, json, html, md",
                    ),
                    response_only=True,
                    status_codes=["400"],
                )
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Collection not found.",
            examples=[
                OpenApiExample(
                    name="Collection not found",
                    value=error_example("not_found", "Not found.", status_code=404),
                    response_only=True,
                    status_codes=["404"],
                )
            ],
        ),
        500: INTERNAL_SERVER_ERROR_500_RESPONSE,
    },
}

DOCUMENTS_BULK_DELETE_POST = {
    "summary": "Delete multiple documents at once",
    "description": "Delete multiple documents at once",
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Documents deleted successfully.",
            examples=[
                OpenApiExample(
                    name="Deleted",
                    value={
                        "message": "Successfully deleted 2 document(s)",
                        "deleted_documents": [
                            {"document_id": 1, "file_name": "report.pdf"},
                            {"document_id": 2, "file_name": "notes.docx"},
                        ],
                    },
                    response_only=True,
                    status_codes=["200"],
                )
            ],
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Validation error.",
            examples=[
                OpenApiExample(
                    name="Validation error",
                    value={"document_ids": ["This field is required."]},
                    response_only=True,
                    status_codes=["400"],
                )
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="One or more documents not found.",
            examples=[
                OpenApiExample(
                    name="Document not found",
                    value=error_example("not_found", "Not found.", status_code=404),
                    response_only=True,
                    status_codes=["404"],
                )
            ],
        ),
        500: INTERNAL_SERVER_ERROR_500_RESPONSE,
    },
}

DOCUMENTS_DOWNLOAD_GET = {
    "summary": "Download one or multiple documents",
    "description": (
        "Download documents by ID. A single document is returned as a file; "
        "multiple documents are bundled into a zip archive."
    ),
    "parameters": [
        OpenApiParameter(
            name="document_ids",
            type=OpenApiTypes.STR,
            location=OpenApiParameter.QUERY,
            required=True,
            description="Comma-separated list of document IDs (e.g. `1,2,3`).",
        )
    ],
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.BINARY,
            description="File or zip archive attachment.",
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Missing or invalid document_ids parameter.",
            examples=[
                OpenApiExample(
                    name="Missing parameter",
                    value=error_example("invalid", "document_ids query parameter is required"),
                    response_only=True,
                    status_codes=["400"],
                )
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="One or more documents not found.",
            examples=[
                OpenApiExample(
                    name="Documents not found",
                    value=error_example(
                        "documents_not_found", "Documents not found: 5, 6", "document_ids"
                    ),
                    response_only=True,
                    status_codes=["404"],
                )
            ],
        ),
    },
}

DOCUMENTS_PREVIEW_GET = {
    "summary": "Preview a single document inline",
    "description": (
        "Return the raw binary content of a single document for inline preview "
        "(`Content-Disposition: inline`). The browser can render supported formats "
        "(pdf, txt, md, json, html, csv) in place; docx has no native preview and "
        "is downloaded instead. Use the download endpoint to force a file download."
    ),
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.BINARY,
            description="Raw file content served inline.",
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Document not found.",
            examples=[
                OpenApiExample(
                    name="Document not found",
                    value=error_example("not_found", "Not found.", status_code=404),
                    response_only=True,
                    status_codes=["404"],
                )
            ],
        ),
    },
}

DOCUMENTS_COPY_POST = {
    "summary": "Copy documents into a target collection",
    "description": (
        "Copy documents into a target collection by ID. Binary content is shared "
        "(not duplicated): new document records point to the same stored content. "
        "Documents whose content is already present in the target collection are "
        "skipped and returned under `skipped`."
    ),
    "responses": {
        201: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Documents copied successfully.",
            examples=[
                OpenApiExample(
                    name="Copied",
                    value={
                        "message": (
                            "Successfully copied 1 document(s), skipped 1 already "
                            "present in the target collection"
                        ),
                        "documents": [
                            {
                                "document_id": 10,
                                "file_name": "report.pdf",
                                "file_type": "pdf",
                                "file_size": 204800,
                                "source_collection": 15,
                            },
                        ],
                        "skipped": [
                            {
                                "document_id": 4,
                                "file_name": "notes.docx",
                                "file_type": "docx",
                                "file_size": 51200,
                                "source_collection": 8,
                            },
                        ],
                    },
                    response_only=True,
                    status_codes=["201"],
                )
            ],
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Validation error.",
            examples=[
                OpenApiExample(
                    name="Validation error",
                    value={"document_ids": ["This field is required."]},
                    response_only=True,
                    status_codes=["400"],
                )
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Target collection or one or more documents not found.",
            examples=[
                OpenApiExample(
                    name="Collection not found",
                    value=error_example(
                        "collection_not_found",
                        "Source collection with id 15 not found",
                        "collection_id",
                    ),
                    response_only=True,
                    status_codes=["404"],
                ),
                OpenApiExample(
                    name="Documents not found",
                    value=error_example(
                        "documents_not_found", "Documents not found: 5, 6", "document_ids"
                    ),
                    response_only=True,
                    status_codes=["404"],
                ),
            ],
        ),
        500: INTERNAL_SERVER_ERROR_500_RESPONSE,
    },
}

DOCUMENTS_IMPORT_FROM_STORAGE_POST = {
    "summary": "Import storage files into a collection",
    "description": (
        "Create documents in a collection from files already in the organization's "
        "storage. Folder ids import every non-system file beneath them. Files with an "
        "unsupported type, over the per-file size limit, or already in the collection "
        "with the same name and size are skipped and listed under `skipped`. Requires "
        "Knowledge Sources create and Files read. Does not start indexing."
    ),
    "request": ImportFromStorageSerializer,
    "responses": {
        201: OpenApiResponse(
            response=ImportFromStorageResponseSerializer,
            description="Documents created from storage files.",
            examples=[
                OpenApiExample(
                    name="Imported",
                    value={
                        "message": "Successfully imported 1 file(s), skipped 1",
                        "documents": [
                            {
                                "document_id": 10,
                                "file_name": "report.pdf",
                                "file_type": "pdf",
                                "file_size": 204800,
                                "source_collection": 3,
                            },
                        ],
                        "skipped": [
                            {
                                "storage_file_id": 42,
                                "path": "reports/data.xlsx",
                                "reason": "unsupported_type",
                            },
                        ],
                    },
                    response_only=True,
                    status_codes=["201"],
                )
            ],
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description=(
                "`{type, errors}`; only `nothing_to_import` fills `errors[0].context.skipped`. "
                "Every 400 this endpoint returns, by `errors[].code`:\n"
                "- `nothing_to_import`: every selected file was skipped, or a selected "
                "folder holds no files; `context.skipped` lists the skipped files with the "
                "same items as a 201.\n"
                "- `storage_import_limit_exceeded`: too many files or bytes selected.\n"
                "- `upload_rejected`: the downloaded files failed upload validation.\n"
                "- `invalid`: the body failed validation: `storage_file_ids` missing, "
                "empty, not a list of positive integers, or longer than the selection cap.\n"
                "- `parse_error`: the body is not valid JSON.\n"
                "- `error`: `collection_id` in the path is not an integer.\n"
                "- `org_context_required`: the `X-Organization-Id` header is missing or "
                "not an integer."
            ),
            examples=[
                OpenApiExample(
                    name="Nothing importable",
                    value=error_example(
                        NothingToImportException.default_code,
                        NothingToImportException.default_detail,
                        context={
                            "skipped": [
                                {
                                    "storage_file_id": 42,
                                    "path": "reports/data.xlsx",
                                    "reason": "unsupported_type",
                                },
                            ]
                        },
                    ),
                    response_only=True,
                    status_codes=["400"],
                ),
                OpenApiExample(
                    name="Limit exceeded",
                    value=error_example(
                        StorageImportLimitExceededException.default_code,
                        "Cannot import 2500 files at once; the limit is 2000",
                    ),
                    response_only=True,
                    status_codes=["400"],
                ),
                OpenApiExample(
                    name="Files rejected by upload validation",
                    value=error_example(
                        UploadRejectedException.default_code,
                        "Upload rejected. Archive 'report.docx' expands to more than "
                        "52428800 bytes",
                    ),
                    response_only=True,
                    status_codes=["400"],
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="Caller lacks Knowledge Sources create or Files read.",
        ),
        404: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description=(
                "The collection or at least one storage id is not in the active "
                "organization, or is a system file. The response never names the id."
            ),
            examples=[
                OpenApiExample(
                    name="Not found",
                    value=error_example("not_found", "Not found.", status_code=404),
                    response_only=True,
                    status_codes=["404"],
                )
            ],
        ),
    },
}

COLLECTION_DOCUMENTS_LIST_GET = {
    "summary": "List the documents of a collection",
    "description": "List the documents of a collection, one page at a time.\n\nURL: GET /source-collections/{id}/documents/",
    "parameters": PAGE_PARAMETERS,
    "responses": {
        200: OpenApiResponse(
            response=paged_object_serializer(
                "CollectionDocumentsPage",
                collection_id=serializers.IntegerField(),
                collection_name=serializers.CharField(),
                document_count=serializers.IntegerField(help_text="Documents on all pages."),
                documents=DocumentListSerializer(many=True),
            ),
            description="Documents listed successfully.",
            examples=[
                OpenApiExample(
                    name="Documents listed",
                    value={
                        "collection_id": 3,
                        "collection_name": "Research Papers",
                        "document_count": 2,
                        "next": None,
                        "previous": None,
                        "documents": [
                            {
                                "document_id": 1,
                                "file_name": "report.pdf",
                                "file_type": "pdf",
                                "file_size": 204800,
                            },
                            {
                                "document_id": 2,
                                "file_name": "notes.docx",
                                "file_type": "docx",
                                "file_size": 51200,
                            },
                        ],
                    },
                    response_only=True,
                    status_codes=["200"],
                )
            ],
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Invalid collection_id parameter.",
            examples=[
                OpenApiExample(
                    name="Invalid collection_id",
                    value=error_example(
                        "error", "Invalid collection_id: 'abc'. Must be a valid integer."
                    ),
                    response_only=True,
                    status_codes=["400"],
                )
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Collection not found.",
            examples=[
                OpenApiExample(
                    name="Collection not found",
                    value=error_example("not_found", "Not found.", status_code=404),
                    response_only=True,
                    status_codes=["404"],
                )
            ],
        ),
    },
}
