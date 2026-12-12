from pydantic import BaseModel, Field

from app.integrations.clients import Provider
from app.tools.base import BaseTool
from app.tools.social import require_instagram_id


class ReadMediaInput(BaseModel):
    limit: int = Field(default=5, ge=1, le=25, description="Cantidad de publicaciones a leer")


class InstagramReadMedia(BaseTool):
    name = "instagram_read_media"
    description = "Lee las últimas publicaciones de la cuenta de Instagram configurada."
    input_model = ReadMediaInput
    provider = Provider.META

    async def execute(self, args: ReadMediaInput) -> dict:
        account_id = require_instagram_id()
        async with self.http_client() as client:
            response = await client.get(
                f"/{account_id}/media",
                params={
                    "fields": "id,caption,media_type,timestamp,permalink",
                    "limit": args.limit,
                },
            )
            response.raise_for_status()
        return {"media": response.json().get("data", [])}


class PublishPhotoInput(BaseModel):
    image_url: str = Field(
        pattern=r"^https://", description="URL pública https de la imagen (JPEG) a publicar"
    )
    caption: str = Field(default="", max_length=2200, description="Texto de la publicación")


class InstagramPublishPhoto(BaseTool):
    name = "instagram_publish_photo"
    description = "Publica una foto en la cuenta de Instagram configurada. Requiere aprobación."
    input_model = PublishPhotoInput
    provider = Provider.META
    critical = True

    async def execute(self, args: PublishPhotoInput) -> dict:
        account_id = require_instagram_id()
        async with self.http_client() as client:
            container = await client.post(
                f"/{account_id}/media", data={"image_url": args.image_url, "caption": args.caption}
            )
            container.raise_for_status()
            published = await client.post(
                f"/{account_id}/media_publish", data={"creation_id": container.json()["id"]}
            )
            published.raise_for_status()
        return {"media_id": published.json()["id"]}


TOOLS = [InstagramReadMedia, InstagramPublishPhoto]
