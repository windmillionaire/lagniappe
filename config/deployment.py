
from collections.abc import Mapping, MutableMapping


class DeploymentSettingsError(ValueError):
    """Raised when deployment settings cannot be applied safely."""


# Interpret saved settings when they are next used by Admin or deployment.
_CLASS_REPLACEMENTS = {"B1": "B2", "F1": "F2", "B4_1G": "B4", "F4_1G": "F4"}


def _deployment_class(value: object) -> str:
    from config import constants

    if not isinstance(value, str):
        raise DeploymentSettingsError("Instance class must be a string.")
    name = value.upper()
    name = _CLASS_REPLACEMENTS.get(name, name)
    if name not in (*constants.BASIC_INSTANCE_CLASSES, *constants.AUTOMATIC_INSTANCE_CLASSES):
        raise DeploymentSettingsError(f"Unknown instance class {name!r}.")
    return name


GUNICORN_THREADS_PER_WORKER = 4


def gunicorn_worker_count(instance_class: str) -> int:
    """Return the managed Gunicorn worker count for a normalized App Engine class."""
    return 4 if instance_class in ("B4", "F4", "B8") else 2


def gunicorn_concurrency(instance_class: str) -> int:
    """Return the total concurrent Gunicorn request slots for an App Engine class."""
    return gunicorn_worker_count(instance_class) * GUNICORN_THREADS_PER_WORKER


def gunicorn_entrypoint(instance_class: str) -> str:
    """Build the managed Gunicorn command for a normalized App Engine class."""
    from config import constants

    workers = gunicorn_worker_count(instance_class)
    # Disable HTTP/1.1 keep-alive on localhost loopback so gthread workers never
    # race App Engine's local nginx reverse proxy with 2s idle closes (502 on POST).
    return (
        f"gunicorn -t {constants.GUNICORN_TIMEOUT_SECONDS} "
        f"--worker-class gthread -w {workers} --threads {GUNICORN_THREADS_PER_WORKER} --keep-alive 0 -b :$PORT main:app"
    )


def apply_instance_profile(
    descriptor: MutableMapping[str, object],
    app_settings: MutableMapping[str, object],
) -> None:
    """Refresh the managed server settings without changing the scaling policy."""
    from config import constants

    instance_class = _deployment_class(
        descriptor.get("instance_class")
        or app_settings.get("DEPLOY_INSTANCE_CLASS")
        or constants.DEFAULT_DEPLOYMENT_SETTINGS["DEPLOY_INSTANCE_CLASS"]
    )
    descriptor["instance_class"] = app_settings["DEPLOY_INSTANCE_CLASS"] = instance_class
    descriptor["entrypoint"] = gunicorn_entrypoint(instance_class)
    app_settings.pop("DEPLOY_WORKER_COUNT", None)
    if "DEPLOY_MIN_IDLE_INSTANCES" in app_settings:
        legacy_min = app_settings.pop("DEPLOY_MIN_IDLE_INSTANCES")
        app_settings.setdefault("DEPLOY_MIN_INSTANCES", legacy_min)


def _deployment_int(
    settings,
    defaults,
    key,
    label,
    min_value=1,
    *,
    legacy_key=None,
):
    value = settings.get(key)
    if value is None and legacy_key is not None:
        value = settings.get(legacy_key)
    if value is None:
        value = defaults[key]
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise DeploymentSettingsError(
            f"{label} must be an integer greater than or equal to {min_value}."
        ) from None

    if parsed < min_value:
        raise DeploymentSettingsError(
            f"{label} must be an integer greater than or equal to {min_value}."
        )

    return str(parsed)


def normalize_deployment_settings(
    deployment_settings: Mapping[str, object] | None,
) -> dict[str, object]:
    from config import constants

    defaults = dict(constants.DEFAULT_DEPLOYMENT_SETTINGS)
    if not deployment_settings:
        return dict(defaults)

    scaling_type = deployment_settings.get(
        "DEPLOY_SCALING_TYPE", defaults["DEPLOY_SCALING_TYPE"]
    )
    if not isinstance(scaling_type, str) or scaling_type not in constants.SCALING_TYPES:
        raise DeploymentSettingsError("Scaling type must be automatic or basic.")

    max_instances = _deployment_int(
        deployment_settings, defaults, "DEPLOY_MAX_INSTANCES", "Instance count"
    )
    instance_class = _deployment_class(
        deployment_settings.get("DEPLOY_INSTANCE_CLASS", defaults["DEPLOY_INSTANCE_CLASS"])
    )
    min_instances = _deployment_int(
        deployment_settings,
        defaults,
        "DEPLOY_MIN_INSTANCES",
        "Minimum instances",
        min_value=0,
        legacy_key="DEPLOY_MIN_IDLE_INSTANCES",
    )
    idle_timeout = deployment_settings.get(
        "DEPLOY_IDLE_TIMEOUT", defaults["DEPLOY_IDLE_TIMEOUT"]
    )

    valid_classes = (
        constants.AUTOMATIC_INSTANCE_CLASSES
        if scaling_type == "automatic"
        else constants.BASIC_INSTANCE_CLASSES
    )
    if instance_class not in valid_classes:
        raise DeploymentSettingsError(
            f"{scaling_type.title()} scaling requires one of: {', '.join(valid_classes)}."
        )

    if scaling_type == "automatic" and int(min_instances) > int(max_instances):
        raise DeploymentSettingsError(
            "Minimum instances cannot exceed max instances."
        )

    return {
        "DEPLOY_SCALING_TYPE": scaling_type,
        "DEPLOY_INSTANCE_CLASS": instance_class,
        "DEPLOY_MAX_INSTANCES": max_instances,
        "DEPLOY_MIN_INSTANCES": min_instances,
        "DEPLOY_IDLE_TIMEOUT": idle_timeout,
    }


def apply_deployment_settings(
    app_config: MutableMapping[str, object] | None = None,
    app_settings: MutableMapping[str, object] | None = None,
    updated_settings: Mapping[str, object] | None = None,
    *,
    # Older setup processes pass this keyword after switching the checkout.
    enforce_worker_limit: bool = True,
) -> MutableMapping[str, object]:
    from config import constants

    try:
        from config import SETTINGS
    except ImportError:
        SETTINGS = None

    if updated_settings is None and app_settings is None:
        if SETTINGS is None:
            raise RuntimeError("SETTINGS is required when app config is not provided.")
        deployment_settings = app_config or SETTINGS.APP
        target_app_config = SETTINGS.DEPLOY
        target_app_settings = SETTINGS.APP
    elif updated_settings is None:
        deployment_settings = app_settings
        if app_config is None:
            if SETTINGS is None:
                raise RuntimeError(
                    "SETTINGS is required when app config is not provided."
                )
            target_app_config = SETTINGS.DEPLOY
        else:
            target_app_config = app_config
        target_app_settings = SETTINGS.APP if SETTINGS is not None else {}
    else:
        deployment_settings = updated_settings
        if app_config is None:
            if SETTINGS is None:
                raise RuntimeError(
                    "SETTINGS is required when app config is not provided."
                )
            target_app_config = SETTINGS.DEPLOY
        else:
            target_app_config = app_config
        if app_settings is not None:
            target_app_settings = app_settings
        elif SETTINGS is not None:
            target_app_settings = SETTINGS.APP
        else:
            target_app_settings = {}

    settings = normalize_deployment_settings(deployment_settings)
    target_app_settings.update(settings)

    target_app_config["runtime"] = constants.RUNTIME
    target_app_config["instance_class"] = settings["DEPLOY_INSTANCE_CLASS"]
    apply_instance_profile(target_app_config, target_app_settings)
    configured_inbound_services = target_app_config.get("inbound_services") or []
    if isinstance(configured_inbound_services, (list, tuple)):
        inbound_services = list(configured_inbound_services)
    else:
        inbound_services = [configured_inbound_services]

    if settings["DEPLOY_SCALING_TYPE"] == "automatic":
        target_app_config.pop("basic_scaling", None)
        target_app_config["automatic_scaling"] = {
            "min_instances": settings["DEPLOY_MIN_INSTANCES"],
            "max_instances": settings["DEPLOY_MAX_INSTANCES"],
            "max_concurrent_requests": gunicorn_concurrency(
                str(settings["DEPLOY_INSTANCE_CLASS"])
            ),
        }
        for service in constants.AUTOMATIC_INBOUND_SERVICES:
            if service not in inbound_services:
                inbound_services.append(service)
        target_app_config["inbound_services"] = inbound_services
    else:
        target_app_config.pop("automatic_scaling", None)
        target_app_config["basic_scaling"] = {
            "max_instances": settings["DEPLOY_MAX_INSTANCES"],
            "idle_timeout": settings["DEPLOY_IDLE_TIMEOUT"],
        }
        automatic_services = set(constants.AUTOMATIC_INBOUND_SERVICES)
        inbound_services = [
            service for service in inbound_services if service not in automatic_services
        ]
        if inbound_services:
            target_app_config["inbound_services"] = inbound_services
        else:
            target_app_config.pop("inbound_services", None)

    return target_app_config
