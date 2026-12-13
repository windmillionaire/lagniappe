
from collections.abc import Mapping, MutableMapping


class DeploymentSettingsError(ValueError):
    """Raised when deployment settings cannot be applied safely."""


# Interpret legacy classes when they are next used by Admin or deployment.
_CLASS_REPLACEMENTS = {
    "B1": "F2",
    "B2": "F2",
    "F1": "F2",
    "B4": "F4",
    "B4_1G": "F4",
    "B8": "F4",
    "F4_1G": "F4",
}
_LEGACY_BASIC_CLASSES = frozenset({"B1", "B2", "B4", "B4_1G", "B8"})


def _deployment_class(value: object) -> str:
    from config import constants

    if not isinstance(value, str):
        raise DeploymentSettingsError("Instance class must be a string.")
    name = value.upper()
    name = _CLASS_REPLACEMENTS.get(name, name)
    if name not in constants.AUTOMATIC_INSTANCE_CLASSES:
        raise DeploymentSettingsError(f"Unknown instance class {name!r}.")
    return name


GUNICORN_THREADS_PER_WORKER = 4


def gunicorn_worker_count(instance_class: str) -> int:
    """Return the managed Gunicorn worker count for a normalized App Engine class."""
    normalized = _CLASS_REPLACEMENTS.get(instance_class.upper(), instance_class.upper())
    return 4 if normalized == "F4" else 2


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
    app_settings.pop("DEPLOY_IDLE_TIMEOUT", None)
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

    raw_scaling_type = deployment_settings.get(
        "DEPLOY_SCALING_TYPE", defaults["DEPLOY_SCALING_TYPE"]
    )
    if not isinstance(raw_scaling_type, str) or raw_scaling_type not in (
        *constants.SCALING_TYPES,
        "basic",
    ):
        raise DeploymentSettingsError("Scaling type must be automatic.")

    raw_instance_class = deployment_settings.get(
        "DEPLOY_INSTANCE_CLASS", defaults["DEPLOY_INSTANCE_CLASS"]
    )
    instance_class = _deployment_class(raw_instance_class)
    migrated_from_basic = raw_scaling_type == "basic" or (
        isinstance(raw_instance_class, str)
        and raw_instance_class.upper() in _LEGACY_BASIC_CLASSES
        and raw_scaling_type != "automatic"
    )
    scaling_type = "automatic"

    max_instances = _deployment_int(
        deployment_settings, defaults, "DEPLOY_MAX_INSTANCES", "Instance count"
    )
    if migrated_from_basic:
        # Legacy basic-scaling installs stored an unused DEPLOY_MIN_INSTANCES default
        # of "1"; reset to "0" during migration so they continue scaling to zero.
        min_instances = "0"
    else:
        min_instances = _deployment_int(
            deployment_settings,
            defaults,
            "DEPLOY_MIN_INSTANCES",
            "Minimum instances",
            min_value=0,
            legacy_key="DEPLOY_MIN_IDLE_INSTANCES",
        )

    if int(min_instances) > int(max_instances):
        raise DeploymentSettingsError(
            "Minimum instances cannot exceed max instances."
        )

    return {
        "DEPLOY_SCALING_TYPE": scaling_type,
        "DEPLOY_INSTANCE_CLASS": instance_class,
        "DEPLOY_MAX_INSTANCES": max_instances,
        "DEPLOY_MIN_INSTANCES": min_instances,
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
    target_app_settings.pop("DEPLOY_IDLE_TIMEOUT", None)

    target_app_config["runtime"] = constants.RUNTIME
    target_app_config["instance_class"] = settings["DEPLOY_INSTANCE_CLASS"]
    apply_instance_profile(target_app_config, target_app_settings)
    configured_inbound_services = target_app_config.get("inbound_services") or []
    if isinstance(configured_inbound_services, (list, tuple)):
        inbound_services = list(configured_inbound_services)
    else:
        inbound_services = [configured_inbound_services]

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

    return target_app_config
