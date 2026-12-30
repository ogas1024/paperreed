from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from paperreed.api.container import ServiceContainer
from paperreed.api.deps import get_container, parse_if_match_revision, require_actor
from paperreed.core.db import Actor
from paperreed.modules.projects.schemas import (
    ProjectCreateRequest,
    ProjectDetailResponse,
    ProjectDocumentsPutRequest,
    ProjectDTO,
    ProjectListResponse,
    ProjectRecommendationRequest,
    ProjectRecommendationResponse,
    ProjectUpdateRequest,
)

router = APIRouter(prefix="/api/v1", tags=["projects"])


@router.get("/projects", response_model=ProjectListResponse)
def list_projects(
    include_archived: bool = Query(default=False),
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> ProjectListResponse:
    return container.projects.list_projects(actor, include_archived=include_archived)


@router.post("/projects", response_model=ProjectDetailResponse, status_code=201)
def create_project(
    body: ProjectCreateRequest,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> ProjectDetailResponse:
    return container.projects.create_project(actor, body)


@router.get("/projects/{project_id}", response_model=ProjectDetailResponse)
def get_project_detail(
    project_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> ProjectDetailResponse:
    return container.projects.get_project_detail(actor, project_id)


@router.patch("/projects/{project_id}", response_model=ProjectDTO)
def update_project(
    project_id: UUID,
    body: ProjectUpdateRequest,
    actor: Actor = Depends(require_actor),
    if_match: int | None = Depends(parse_if_match_revision),
    container: ServiceContainer = Depends(get_container),
) -> ProjectDTO:
    return container.projects.update_project(actor, project_id, body, if_match=if_match)


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(
    project_id: UUID,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> Response:
    container.projects.delete_project(actor, project_id)
    return Response(status_code=204)


@router.put("/projects/{project_id}/documents", response_model=ProjectDetailResponse)
def put_project_documents(
    project_id: UUID,
    body: ProjectDocumentsPutRequest,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> ProjectDetailResponse:
    return container.projects.set_project_documents(actor, project_id, body)


@router.post("/projects/{project_id}/recommendations", response_model=ProjectRecommendationResponse)
def recommend_project_papers(
    project_id: UUID,
    body: ProjectRecommendationRequest,
    actor: Actor = Depends(require_actor),
    container: ServiceContainer = Depends(get_container),
) -> ProjectRecommendationResponse:
    return container.projects.recommend_library_papers(
        actor,
        project_id=project_id,
        topic=body.topic,
        top_k=body.top_k,
    )
