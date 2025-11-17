from rest_framework.renderers import JSONRenderer
from rest_framework.utils.serializer_helpers import ReturnList


class CustomJSONRenderer(JSONRenderer):
    def render(self, data, media_type=None, renderer_context=None):
        context_response = renderer_context["response"]
        message = ""
        success = False

        if context_response.exception:
            errors = context_response.data
            if isinstance(errors, dict):
                while isinstance(errors, dict):
                    value = errors.popitem()[1]
                    if isinstance(value, list) and value:
                        if isinstance(value[0], dict):
                            errors = value[0]
                        else:
                            message = str(value[0])
                            break
                    elif isinstance(value, dict) and value:
                        errors = value
                    elif not isinstance(value, list):
                        message = str(value)
                        break

            elif isinstance(errors, ReturnList):
                for error in errors:
                    for field, error_list in error.items():
                        if (
                            field == "email"
                            and isinstance(error_list, list)
                            and error_list
                        ):
                            message = str(error_list[0])
                            break
                        if isinstance(error_list, list) and error_list:
                            message = str(error_list[0])
                            break
                    if message:
                        break
            elif isinstance(errors, list):
                for error in errors:
                    message = str(error)
                    break
            data = {}

        elif isinstance(data, dict):
            message = data.pop("message", "")
            success = 200 <= context_response.status_code < 400

        response = {
            "success": success,
            "status_code": context_response.status_code,
            "message": message,
            "data": data if data and not context_response.exception else {},
        }

        return super().render(response, media_type, renderer_context)
