"""Flask Blueprint registration for AirLift Studio."""


def register_blueprints(flask_app):
    from backend.routes.pages import bp as pages_bp
    from backend.routes.auth_routes import bp as auth_bp
    from backend.routes.build_routes import bp as build_bp
    from backend.routes.ota_routes import bp as ota_bp
    from backend.routes.serial_routes import bp as serial_bp
    from backend.routes.library_routes import bp as library_bp
    from backend.routes.collab_routes import bp as collab_bp
    from backend.routes.settings_routes import bp as settings_bp
    from backend.routes.update_routes import bp as update_bp

    for bp in (
        pages_bp,
        auth_bp,
        build_bp,
        ota_bp,
        serial_bp,
        library_bp,
        collab_bp,
        settings_bp,
        update_bp,
    ):
        flask_app.register_blueprint(bp)
