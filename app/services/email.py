from email.message import EmailMessage
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import logging
from pathlib import Path

import aiosmtplib
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Company, Order, Payment
from app.models.order import ORDER_STATUS_DISPLAY
from app.templating import templates

logger = logging.getLogger(__name__)


async def _send_mime_message(msg: EmailMessage | MIMEMultipart) -> None:
    settings = get_settings()
    if not settings.email_host:
        logger.info(
            "SMTP not configured; skipping email to=%s subject=%s",
            msg.get("To"),
            msg.get("Subject"),
        )
        return
    try:
        await aiosmtplib.send(
            msg,
            hostname=settings.email_host,
            port=settings.email_port,
            username=settings.email_host_user or None,
            password=settings.email_host_password or None,
            start_tls=settings.email_use_tls,
        )
    except Exception as exc:
        logger.warning("Failed to send email (%s): %s", msg.get("Subject"), exc)


def _format_from(company: Company | None) -> str:
    settings = get_settings()
    sender = settings.email_host_user or "noreply@localhost"
    if company and company.name:
        return f"{company.name} <{sender}>"
    return sender


async def send_plain_email(
    db: AsyncSession,
    *,
    subject: str,
    body: str,
    to_email: str,
) -> None:
    company_res = await db.execute(select(Company).limit(1))
    company = company_res.scalar_one_or_none()

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = _format_from(company)
    msg["To"] = to_email
    msg.set_content(body)
    await _send_mime_message(msg)


async def send_order_invoice_email(
    db: AsyncSession,
    *,
    order: Order,
    payment: Payment,
    ordered_products: list,
    user_email: str | None = None,
    mail_subject: str = "",
) -> None:
    recipient = user_email or order.email
    subtotal = sum(item.product_price * item.quantity for item in ordered_products)

    company_res = await db.execute(select(Company).limit(1))
    company = company_res.scalar_one_or_none()

    logo_cid = None
    mime_logo = None
    if company and company.logo:
        logo_path = get_settings().media_root / company.logo
        if logo_path.is_file():
            try:
                ext = Path(logo_path).suffix.lower().lstrip(".")
                subtype = "jpeg" if ext == "jpg" else (ext or "png")
                mime_logo = MIMEImage(logo_path.read_bytes(), _subtype=subtype)
                mime_logo.add_header("Content-ID", "<logo>")
                mime_logo.add_header("Content-Disposition", "inline", filename=f"logo.{subtype}")
                logo_cid = "logo"
            except OSError:
                logo_cid = None

    template = templates.env.get_template("orders/order_invoice_email.html")
    html_message = template.render(
        order=order,
        ordered_products=ordered_products,
        subtotal=subtotal,
        payment=payment,
        company=company,
        logo_cid=logo_cid,
        status=ORDER_STATUS_DISPLAY.get(order.status, order.status),
    )

    text_message = (
        f"Hi {order.first_name},\n\n"
        f"{mail_subject}\n\n"
        f"Order Number: {order.order_number}\n"
        f"Grand Total: LKR {order.order_total}\n"
    )

    root = MIMEMultipart("related")
    root["Subject"] = mail_subject
    root["From"] = _format_from(company)
    root["To"] = recipient

    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText(text_message, "plain", "utf-8"))
    alt.attach(MIMEText(html_message, "html", "utf-8"))
    root.attach(alt)

    if mime_logo is not None:
        root.attach(mime_logo)

    await _send_mime_message(root)
