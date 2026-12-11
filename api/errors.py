"""API 오류 응답 형식을 한 곳에서 정한다.

모든 오류는 {"error": {"code": ..., "message": ...}} 모양으로 돌려준다.
Day 4 MCP tool의 오류 응답도 같은 모양을 쓰면 화면과 Agent가 똑같이 처리할 수 있다.
"""
from flask import jsonify


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def error_response(status, code, message):
    return jsonify({"error": {"code": code, "message": message}}), status


def register_error_handlers(app):
    @app.errorhandler(ApiError)
    def handle_api_error(err):
        return error_response(err.status, err.code, err.message)

    @app.errorhandler(404)
    def handle_404(_err):
        return error_response(404, "not_found", "요청한 주소를 찾을 수 없습니다.")

    @app.errorhandler(405)
    def handle_405(_err):
        return error_response(405, "method_not_allowed", "허용되지 않는 요청 방식입니다.")

    @app.errorhandler(500)
    def handle_500(_err):
        return error_response(500, "internal_error", "서버 내부 오류가 발생했습니다.")
