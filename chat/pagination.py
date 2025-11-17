from rest_framework.pagination import CursorPagination
from rest_framework.pagination import PageNumberPagination


class ChatMessageCursorPagination(PageNumberPagination):
    """
    - ChatMessageCursorPagination
    - Custom pagination for chat messages.
    - This pagination class is used to paginate chat messages in a chat application.
    - It uses cursor-based pagination to efficiently navigate through messages.

    Attributes:
        page_size (int): Number of messages per page.
        ordering (str): Default ordering of messages by timestamp.
    """
    page_size = 15
    ordering = '-human_message_timestamp' 
    page_size_query_param = "page_size"

class ChatCursorPagination(PageNumberPagination):
    """
    Cursor pagination for Chat list.
    Ordering fields must exist in the queryset returned by the view.
    """
    page_size = 20
    # Multiple ordering fields are supported; keep it stable with chat_id at the end.
    ordering = ['-has_message', '-last_activity', '-chat_id']
    page_size_query_param = "page_size"