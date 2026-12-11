from hashlib import sha256
from secrets import token_urlsafe
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Path, Request, Response
from fastapi.responses import RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, HttpUrl, StringConstraints
from sqlalchemy import delete, func, select, update

from url_shortener.db import DbSession, Link, Tenant

app = FastAPI(title='URL Shortener', docs_url=None, redoc_url=None)
bearer = HTTPBearer(auto_error=False)


def authenticated_tenant(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)], session: DbSession
) -> str:
    """Resolve a verified bearer token to its tenant."""
    if credentials is not None:
        token_hash = sha256(credentials.credentials.encode()).hexdigest()
        tenant_id = session.scalar(select(Tenant.id).where(Tenant.token_hash == token_hash))
        if tenant_id is not None:
            return tenant_id
    raise HTTPException(401, 'Valid bearer token required.', headers={'WWW-Authenticate': 'Bearer'})


TenantId = Annotated[str, Depends(authenticated_tenant)]
LinkId = Annotated[int, Path(gt=0, le=2_147_483_647)]


def owned_link(link_id: LinkId, tenant_id: TenantId, session: DbSession) -> Link:
    """Load a link only if the caller owns it."""
    link = session.scalar(select(Link).where(Link.id == link_id, Link.tenant_id == tenant_id))
    if link is None:
        raise HTTPException(404, 'Link not found.')
    return link


OwnedLink = Annotated[Link, Depends(owned_link)]


class RegisterTenant(BaseModel):
    """An organisation's display name."""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r'^[^\x00]+$')]


class Registration(BaseModel):
    """The new tenant and its one-time bearer token."""

    tenant_id: str
    name: str
    plan: str
    max_links: int
    token: str


class CreateLink(BaseModel):
    """Destination for a new short link."""

    target_url: HttpUrl


class LinkStats(BaseModel):
    """Number of redirects issued for a link."""

    id: int
    click_count: int


class LinkResponse(LinkStats):
    """Management ID, destination, and shareable URL."""

    target_url: str
    short_url: str

    @classmethod
    def from_link(cls, request: Request, link: Link) -> LinkResponse:
        """Build the API response for a stored link."""
        return cls(
            id=link.id,
            click_count=link.click_count,
            target_url=link.target_url,
            short_url=str(request.url_for('follow_link', code=link.code)),
        )


class LinkList(BaseModel):
    """A tenant's plan, quota, and current links."""

    plan: str
    max_links: int
    total_clicks: int
    links: list[LinkResponse]


@app.post('/register', status_code=201)
def register(body: RegisterTenant, response: Response, session: DbSession) -> Registration:
    """Register a Basic tenant and issue its bearer token."""
    token = token_urlsafe(32)
    tenant = Tenant(
        id=uuid4().hex, name=body.name, plan='Basic', max_links=2, token_hash=sha256(token.encode()).hexdigest()
    )
    result = Registration(
        tenant_id=tenant.id, name=tenant.name, plan=tenant.plan, max_links=tenant.max_links, token=token
    )
    session.add(tenant)
    session.commit()
    response.headers['Cache-Control'] = 'no-store'
    return result


@app.post('/links', status_code=201)
def create_link(body: CreateLink, request: Request, tenant_id: TenantId, session: DbSession) -> LinkResponse:
    """Create a short link if the tenant has room on its plan."""
    # Lock the tenant until commit so concurrent creates cannot exceed its limit.
    tenant = session.get_one(Tenant, tenant_id, with_for_update=True)
    count = session.execute(select(func.count()).select_from(Link).where(Link.tenant_id == tenant_id)).scalar_one()
    if count >= tenant.max_links:
        raise HTTPException(409, {'message': 'Link limit reached.', 'max_links': tenant.max_links})

    link = Link(tenant_id=tenant_id, code=token_urlsafe(12), target_url=str(body.target_url))
    session.add(link)
    session.flush()
    result = LinkResponse.from_link(request, link)
    session.commit()
    return result


@app.get('/links')
def list_links(request: Request, tenant_id: TenantId, session: DbSession) -> LinkList:
    """List links owned by the caller along with their plan limit."""
    tenant = session.get_one(Tenant, tenant_id)
    links = [
        LinkResponse.from_link(request, link)
        for link in session.scalars(select(Link).where(Link.tenant_id == tenant_id).order_by(Link.id))
    ]
    return LinkList(
        plan=tenant.plan,
        max_links=tenant.max_links,
        total_clicks=sum(link.click_count for link in links),
        links=links,
    )


@app.get('/links/{link_id}')
def get_link(request: Request, link: OwnedLink) -> LinkResponse:
    """Get one link owned by the caller."""
    return LinkResponse.from_link(request, link)


@app.get('/links/{link_id}/stats')
def get_link_stats(link: OwnedLink) -> LinkStats:
    """Get the redirect count for a link owned by the caller."""
    return LinkStats(id=link.id, click_count=link.click_count)


@app.delete('/links/{link_id}', status_code=204)
def delete_link(link_id: LinkId, tenant_id: TenantId, session: DbSession) -> Response:
    """Delete a link owned by the caller and free a slot."""
    deleted_id = session.scalar(
        delete(Link).where(Link.id == link_id, Link.tenant_id == tenant_id).returning(Link.id),
    )
    if deleted_id is None:
        raise HTTPException(404, 'Link not found.')
    session.commit()
    return Response(status_code=204)


@app.get('/r/{code}', status_code=307, response_class=RedirectResponse)
def follow_link(code: str, session: DbSession) -> RedirectResponse:
    """Redirect anyone with a shareable code to its destination."""
    target_url = session.scalar(
        update(Link).where(Link.code == code).values(click_count=Link.click_count + 1).returning(Link.target_url)
    )
    if target_url is None:
        raise HTTPException(404, 'Link not found.')
    session.commit()
    return RedirectResponse(target_url, headers={'Cache-Control': 'no-store'})
