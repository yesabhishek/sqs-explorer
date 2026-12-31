"""Turns botocore exceptions into sentences that say what to do next."""

from contextlib import contextmanager

from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)

from .types import AwsError

DENIED = {"AccessDenied", "AccessDeniedException", "AuthorizationError", "UnauthorizedOperation"}
MESSAGES = {
    "InvalidClientTokenId": "AWS doesn't recognise that access key ID. Check that you copied all of it.",
    "UnrecognizedClientException": "AWS doesn't recognise that access key ID. Check that you copied all of it.",
    "SignatureDoesNotMatch": "The secret access key doesn't match the access key ID. Copy it again.",
    "InvalidSignatureException": "The secret access key doesn't match the access key ID. Copy it again.",
    "ExpiredToken": "These temporary keys have expired. Get new ones and connect again.",
    "ExpiredTokenException": "These temporary keys have expired. Get new ones and connect again.",
    "QueueDoesNotExist": "That queue no longer exists.",
    "NonExistentQueue": "That queue no longer exists.",
    "QueueNameExists": "A queue with that name already exists, with different settings.",
    "QueueAlreadyExists": "A queue with that name already exists, with different settings.",
    "QueueDeletedRecently": "A queue with that name was just deleted. AWS makes you wait 60 seconds.",
    "PurgeQueueInProgress": "This queue was emptied less than a minute ago. Wait 60 seconds and try again.",
    "ReceiptHandleIsInvalid": "Something else picked this message up since you looked. Look again first.",
    "Throttling": "AWS is asking us to slow down. Wait a few seconds and try again.",
    "ThrottlingException": "AWS is asking us to slow down. Wait a few seconds and try again.",
    "RequestThrottled": "AWS is asking us to slow down. Wait a few seconds and try again.",
}


def short_code(error: ClientError) -> str:
    """'AWS.SimpleQueueService.NonExistentQueue' and 'QueueDoesNotExist' both mean one thing."""
    return error.response.get("Error", {}).get("Code", "").rsplit(".", 1)[-1]


def translate(error: Exception, action: str) -> AwsError:
    if isinstance(error, ClientError):
        code = short_code(error)
        if code in DENIED:
            return AwsError(f"Your AWS user isn't allowed to do this. It needs {action}.", code=code, action=action)
        if error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0) >= 500:
            return AwsError("AWS had a problem answering. Try again in a moment.", code=code, action=action)
        if "receipt handle has expired" in str(error):
            code = "ReceiptHandleIsInvalid"
        fallback = error.response.get("Error", {}).get("Message") or "AWS refused the request."
        return AwsError(MESSAGES.get(code, fallback), code=code, action=action)
    if isinstance(error, (EndpointConnectionError, ConnectTimeoutError, ReadTimeoutError)):
        return AwsError("Can't reach AWS. Check your internet connection and the region.", code="Network")
    return AwsError("AWS sent back something unexpected. Try again in a moment.", code=type(error).__name__)


@contextmanager
def explained(action: str):
    """Re-raise anything botocore throws inside the block as an AwsError."""
    try:
        yield
    except (ClientError, BotoCoreError) as error:
        raise translate(error, action) from error
