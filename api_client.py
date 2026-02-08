import logging
import os
import time
import uuid
from dataclasses import asdict, dataclass, replace
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Union

import requests

logger = logging.getLogger(__name__)

# --- Config (env-based, no app dependency) ---
def _env(key: str, default: Optional[str] = None) -> Optional[str]:
    return os.environ.get(key, default)


class _Settings:
    runpod_api_key: Optional[str] = _env("RUNPOD_API_KEY")


settings = _Settings()

# --- Constants ---
RUNPOD_GRAPHQL_URL = "https://api.runpod.io/graphql"
RUNPOD_REST_URL = "https://rest.runpod.io/v1"
DEFAULT_SSH_PUBLIC_KEY_PATH = os.path.expanduser("~/.ssh/id_rsa.pub")


class PodStatus(str, Enum):
    CREATING = "creating"
    RUNNING = "running"
    STOPPED = "stopped"
    DELETED = "deleted"


class ComputeType(str, Enum):
    GPU = "GPU"
    CPU = "CPU"


class CloudType(str, Enum):
    COMMUNITY = "COMMUNITY"
    SECURE = "SECURE"


class RunPodConstants:
    RUNPOD_API_URL = RUNPOD_GRAPHQL_URL
    SSH_PUBLIC_KEY_PATH = _env("RUNPOD_SSH_PUBLIC_KEY_PATH") or DEFAULT_SSH_PUBLIC_KEY_PATH


class GraphQLOperation:
    CPU_FLAVORS = "CpuFlavors"
    SECURE_CPU_TYPES = "SecureCpuTypes"
    GPU_LIST_GPU_TYPES = "GpuListGpuTypes"
    SECURE_GPU_TYPES = "SecureGpuTypes"
    COMMUNITY_GPU_TYPES = "CommunityGpuTypes"


class GraphQLField:
    OPERATION_NAME = "operationName"
    QUERY = "query"
    VARIABLES = "variables"
    DATA = "data"
    ERRORS = "errors"


class HTTPHeader:
    AUTHORIZATION = "Authorization"
    CONTENT_TYPE = "Content-Type"
    BEARER_PREFIX = "Bearer "


class ContentType:
    APPLICATION_JSON = "application/json"


class EnvVar:
    WORKSPACE_MODE = "WORKSPACE_MODE"


class FilePath:
    WORKSPACE_DIR = "/workspace"


class DefaultValue:
    TRUE = "true"


# --- Models (dataclasses) ---
@dataclass
class CPUType:
    instance_id: str
    flavor_id: str
    flavor_name: str
    vcpu_count: int
    ram_gb: float
    disk_limit_per_vcpu: int
    max_disk_size_gb: int
    description: str
    secure_price: Optional[float] = None
    hourly_rate: float = 0
    stock_status: Optional[str] = None


@dataclass
class GPUType:
    id: str
    name: str
    memory_gb: int
    manufacturer: str
    hourly_rate: float
    community_price: Optional[float] = None
    secure_price: Optional[float] = None
    community_cloud: bool = False
    secure_cloud: bool = False
    max_gpu_count: Optional[int] = None
    stock_status: Optional[str] = None
    max_unreserved_gpu_count: Optional[int] = None
    available_gpu_counts: Optional[List[int]] = None
    one_month_price: Optional[float] = None
    one_week_price: Optional[float] = None
    three_month_price: Optional[float] = None
    six_month_price: Optional[float] = None
    one_year_price: Optional[float] = None
    secure_spot_price: Optional[float] = None
    community_spot_price: Optional[float] = None


@dataclass
class CPUOptions:
    vcpu_count: Optional[int] = None
    secure_price: Optional[float] = None
    hourly_rate: Optional[float] = None
    description: Optional[str] = None

    def model_dump(self, exclude_none: bool = False) -> Dict[str, Any]:
        d = asdict(self)
        if exclude_none:
            d = {k: v for k, v in d.items() if v is not None}
        return d


@dataclass
class PodInfo:
    pod_id: str
    status: str
    provider_node: Optional[str]
    gpu_model: Optional[str]
    uptime_seconds: int
    ports: List[Dict[str, Any]]
    ip_address: Optional[str]
    image: Optional[str]
    env_vars: Dict[str, Any]
    compute_type: str
    cpu_details: Optional[Dict[str, Any]] = None
    cpu_instance_id: Optional[str] = None


@dataclass
class PodCreateResponse:
    pod_id: str
    job_id: str
    status: str
    image: str
    gpu_model: str
    hourly_rate: float
    provider_node: Optional[str]
    env_vars: Dict[str, str]
    compute_type: str
    cpu_instance_id: Optional[str] = None
    cpu_details: Optional[Dict[str, Any]] = None


@dataclass
class PodActionResponse:
    pod_id: str
    status: str


@dataclass
class PodResumeResponse:
    pod_id: str
    status: str
    needs_tunnel_restart: bool
    compute_type: str


def _generate_vcpu_candidates(min_vcpu: int, max_vcpu: int) -> List[int]:
    """
    Generate vCPU candidates to probe RunPod CPU specifics.

    RunPod only supports a discrete set of instance sizes. Hitting the API with
    unsupported vCPU counts returns 400s, so we mimic the official tooling and
    keep to a conservative list.
    """
    if min_vcpu > max_vcpu:
        min_vcpu, max_vcpu = max_vcpu, min_vcpu

    allowed_steps = [2, 4, 8, 16, 32]
    candidates = [count for count in allowed_steps if min_vcpu <= count <= max_vcpu]

    # Fallback: if no allowed value falls within the range, include min/max so we
    # at least try the bounds provided by the API.
    if not candidates:
        candidates = [min_vcpu, max_vcpu]

    return sorted({value for value in candidates if value > 0})



def fetch_runpod_cpu_types() -> List[CPUType]:
    """
    Fetch basic CPU-only instance configurations from RunPod GraphQL API.
    
    Returns only basic fields (flavor_id, flavor_name, instance_id, vcpu_count, ram_gb, disk limits).
    For detailed information (pricing, stock status), use fetch_runpod_cpu_type_details().

    Returns:
        List of CPU instance options with basic information only
    """
    logger.info("Fetching basic CPU types from RunPod API")

    api_key = settings.runpod_api_key
    if not api_key:
        raise ValueError("RunPod API key is required")

    headers = {
        HTTPHeader.CONTENT_TYPE: ContentType.APPLICATION_JSON,
        HTTPHeader.AUTHORIZATION: f"{HTTPHeader.BEARER_PREFIX}{api_key}",
    }
    flavor_query = {
        GraphQLField.OPERATION_NAME: GraphQLOperation.CPU_FLAVORS,
        GraphQLField.QUERY: """
        query CpuFlavors {
          cpuFlavors {
            id
            displayName
            minVcpu
            maxVcpu
            ramMultiplier
            diskLimitPerVcpu
          }
        }
        """,
    }

    try:
        response = requests.post(
            RunPodConstants.RUNPOD_API_URL,
            json=flavor_query,
            headers=headers,
            timeout=15,
        )
        response.raise_for_status()
        data = response.json()
        if GraphQLField.ERRORS in data:
            error_message = data[GraphQLField.ERRORS][0]["message"]
            logger.error("RunPod GraphQL CPU API error: %s", error_message)
            raise ValueError(f"RunPod GraphQL CPU API error: {error_message}")

        flavors = data.get(GraphQLField.DATA, {}).get("cpuFlavors", [])
        
        # Build list of all instances (skip expensive specifics fetch)
        cpu_types: List[CPUType] = []
        
        for flavor in flavors:
            flavor_id = flavor.get("id")
            display_name = flavor.get("displayName")
            min_vcpu = int(flavor.get("minVcpu") or 0)
            max_vcpu = int(flavor.get("maxVcpu") or 0)
            ram_multiplier = float(flavor.get("ramMultiplier") or 0)
            disk_limit_per_vcpu = int(flavor.get("diskLimitPerVcpu") or 10)  # Default to 10 if not provided

            if not flavor_id or not display_name or min_vcpu <= 0 or max_vcpu <= 0:
                continue

            for vcpu_count in _generate_vcpu_candidates(min_vcpu, max_vcpu):
                ram_gb = round(vcpu_count * ram_multiplier, 2)
                ram_gb_str = f"{ram_gb}".rstrip("0").rstrip(".") if "." in f"{ram_gb}" else f"{ram_gb}"
                instance_id = f"{flavor_id}-{vcpu_count}-{ram_gb_str}"
                
                max_disk_size_gb = disk_limit_per_vcpu * vcpu_count
                
                cpu_types.append(
                    CPUType(
                        instance_id=instance_id,
                        flavor_id=flavor_id,
                        flavor_name=display_name,
                        vcpu_count=vcpu_count,
                        ram_gb=ram_gb,
                        disk_limit_per_vcpu=disk_limit_per_vcpu,
                        max_disk_size_gb=max_disk_size_gb,
                        description=f"{display_name} • {vcpu_count} vCPU • {ram_gb} GB RAM",
                        # Don't include prices or stock_status in basic list - fetch via details endpoint
                    )
                )

        cpu_types.sort(key=lambda item: (item.flavor_name, item.vcpu_count))

        logger.info("Fetched %d basic CPU types from RunPod API", len(cpu_types))
        return cpu_types

    except Exception as exc:  # pylint: disable=broad-except
        logger.error("Failed to fetch CPU types from RunPod API: %s", exc)
        raise ValueError(f"Failed to fetch CPU types from RunPod API: {exc}")


def fetch_runpod_cpu_type_details(instance_id: str) -> CPUType:
    """
    Fetch detailed information for a specific CPU instance from RunPod GraphQL API.
    
    Uses SecureCpuTypes query to get full details including pricing and stock status.

    Args:
        instance_id: CPU instance ID (e.g., "cpu3-2-4")

    Returns:
        Dict containing full CPU instance details with pricing and stock info
    """
    logger.info(f"Fetching CPU details from RunPod API: {instance_id}")

    api_key = settings.runpod_api_key
    if not api_key:
        raise ValueError("RunPod API key is required")

    # First, get basic CPU info to extract flavor_id
    try:
        basic_cpus = fetch_runpod_cpu_types()
    except Exception as exc:
        # If we can't fetch basic CPU types, we can't proceed
        logger.error(f"Failed to fetch basic CPU types: {exc}")
        raise ValueError(f"Failed to fetch CPU types from RunPod API: {exc}") from exc
    
    basic_cpu = next((c for c in basic_cpus if c.instance_id == instance_id), None)
    
    if not basic_cpu:
        raise ValueError(f"CPU instance '{instance_id}' not found in basic CPU list")

    flavor_id = basic_cpu.flavor_id

    headers = {
        HTTPHeader.CONTENT_TYPE: ContentType.APPLICATION_JSON,
        HTTPHeader.AUTHORIZATION: f"{HTTPHeader.BEARER_PREFIX}{api_key}",
    }
    payload = {
        GraphQLField.OPERATION_NAME: GraphQLOperation.SECURE_CPU_TYPES,
        GraphQLField.VARIABLES: {
            "cpuFlavorInput": {"id": flavor_id},
            "specificsInput": {"dataCenterId": "", "instanceId": instance_id},
        },
        GraphQLField.QUERY: """
        query SecureCpuTypes($cpuFlavorInput: CpuFlavorInput, $specificsInput: SpecificsInput) {
          cpuFlavors(input: $cpuFlavorInput) {
            specifics(input: $specificsInput) {
              stockStatus
              securePrice
            }
          }
        }
        """,
    }
    
    try:
        response = requests.post(
            RunPodConstants.RUNPOD_API_URL,
            json=payload,
            headers=headers,
            timeout=15,
        )
        response.raise_for_status()
        data = response.json()
        
        if GraphQLField.ERRORS in data:
            error_message = data[GraphQLField.ERRORS][0]["message"]
            logger.error("RunPod GraphQL CPU API error: %s", error_message)
            raise ValueError(f"RunPod GraphQL CPU API error: {error_message}")
        
        flavors = data.get(GraphQLField.DATA, {}).get("cpuFlavors") or []
        if not flavors:
            raise ValueError(f"CPU flavor '{flavor_id}' not found in detailed query response")
        
        specifics = flavors[0].get("specifics")
        if isinstance(specifics, list) and specifics:
            specifics_data = specifics[0]
        elif isinstance(specifics, dict):
            specifics_data = specifics
        else:
            raise ValueError(f"No specifics data found for CPU instance '{instance_id}'")

        secure_price = specifics_data.get("securePrice")
        stock_status = specifics_data.get("stockStatus") or "Unknown"

        # Build detailed response by merging basic info with specifics
        # Note: CPU instances are only available on SECURE cloud, so no community_price
        details = replace(
            basic_cpu,
            secure_price=secure_price,
            hourly_rate=secure_price or 0,
            stock_status=stock_status,
        )

        logger.info(f"Fetched CPU details for {instance_id} from RunPod API")
        return details

    except requests.RequestException as exc:
        logger.error(f"Failed to fetch CPU details for {instance_id}: {exc}")
        raise ValueError(f"Failed to fetch CPU details from RunPod API: {exc}")
    except Exception as exc:  # pylint: disable=broad-except
        logger.error(f"Failed to fetch CPU details for {instance_id}: {exc}")
        raise ValueError(f"Failed to fetch CPU details from RunPod API: {exc}")


def fetch_runpod_gpu_types() -> List[GPUType]:
    """
    Fetch basic GPU types information from RunPod GraphQL API.
    
    Returns only basic fields (id, name, memory, basic prices, cloud availability).
    For detailed information (max counts, stock status), use fetch_runpod_gpu_type_details().

    Returns:
        List of GPU types with basic information only
    """
    logger.info("Fetching basic GPU types from RunPod API")

    api_key = settings.runpod_api_key
    if not api_key:
        raise ValueError("RunPod API key is required")

    # Simplified query - no expensive lowestPrice query
    graphql_query = """
    query GpuListGpuTypes {
      gpuTypes {
        id
        displayName
        memoryInGb
        secureCloud
        communityCloud
        manufacturer
        securePrice
        communityPrice
        __typename
      }
    }
    """

    payload = {
        GraphQLField.OPERATION_NAME: GraphQLOperation.GPU_LIST_GPU_TYPES,
        GraphQLField.VARIABLES: {},
        GraphQLField.QUERY: graphql_query,
    }

    try:
        response = requests.post(
            RunPodConstants.RUNPOD_API_URL,
            headers={HTTPHeader.CONTENT_TYPE: ContentType.APPLICATION_JSON},
            json=payload,
            timeout=10,
        )
        response.raise_for_status()

        data = response.json()

        if GraphQLField.ERRORS in data:
            error_message = data[GraphQLField.ERRORS][0]["message"]
            logger.error("RunPod GraphQL API error: %s", error_message)
            raise ValueError(f"RunPod GraphQL API error: {error_message}")

        gpu_types = data.get(GraphQLField.DATA, {}).get("gpuTypes", [])

        formatted_types = []
        for gpu in gpu_types:
            if not gpu.get("communityCloud") and not gpu.get("secureCloud"):
                continue

            hourly_rate = gpu.get("communityPrice") or gpu.get("securePrice") or 0
            formatted_types.append(
                GPUType(
                    id=gpu["id"],
                    name=gpu["displayName"],
                    memory_gb=gpu["memoryInGb"],
                    manufacturer=gpu.get("manufacturer", "Unknown"),
                    hourly_rate=hourly_rate,
                    community_price=gpu.get("communityPrice"),
                    secure_price=gpu.get("securePrice"),
                    community_cloud=gpu.get("communityCloud", False),
                    secure_cloud=gpu.get("secureCloud", False),
                )
            )

        logger.info("Fetched %d basic GPU types from RunPod API", len(formatted_types))
        return formatted_types

    except Exception as exc:  # pylint: disable=broad-except
        logger.error("Failed to fetch GPU types from RunPod API: %s", exc)
        raise ValueError(f"Failed to fetch GPU types from RunPod API: {exc}")


def fetch_runpod_gpu_type_details(gpu_id: str, cloud_type: Union[str, CloudType] = CloudType.COMMUNITY) -> GPUType:
    """
    Fetch detailed information for a specific GPU type from RunPod GraphQL API.
    
    Uses CommunityGpuTypes or SecureGpuTypes queries to get full details including
    max GPU counts, stock status, and available GPU counts.

    Args:
        gpu_id: GPU type ID (e.g., "RTX4090")
        cloud_type: Cloud type ("COMMUNITY" or "SECURE", defaults to COMMUNITY)

    Returns:
        Dict containing full GPU details with pricing, stock, and max counts
    """
    # Normalize cloud_type - handle both enum and string
    if isinstance(cloud_type, str):
        cloud_type = CloudType(cloud_type.upper())
    if cloud_type not in [CloudType.COMMUNITY, CloudType.SECURE]:
        raise ValueError(f"Invalid cloud_type: {cloud_type}. Must be 'COMMUNITY' or 'SECURE'")
    
    logger.info(f"Fetching GPU details from RunPod API: {gpu_id} ({cloud_type})")

    api_key = settings.runpod_api_key
    if not api_key:
        raise ValueError("RunPod API key is required")

    # First, get basic GPU info to build lowestPriceInput
    basic_gpus = fetch_runpod_gpu_types()
    basic_gpu = next((g for g in basic_gpus if g.id == gpu_id), None)
    
    if not basic_gpu:
        raise ValueError(f"GPU type '{gpu_id}' not found in basic GPU list")

    # Build lowestPriceInput based on cloud type
    is_secure = cloud_type == CloudType.SECURE
    memory_gb = basic_gpu.memory_gb
    
    if is_secure:
        lowest_price_input = {
            "gpuCount": 1,
            "minMemoryInGb": memory_gb,
            "minVcpuCount": 2,
            "secureCloud": True,
            "compliance": None,
            "dataCenterId": "",
            "globalNetwork": False,
            "minDisk": 0,
        }
        lowest_price_input = {k: v for k, v in lowest_price_input.items() if v is not None}
        
        query_info = {
            GraphQLField.OPERATION_NAME: GraphQLOperation.SECURE_GPU_TYPES,
            GraphQLField.QUERY: """
            query SecureGpuTypes($lowestPriceInput: GpuLowestPriceInput, $gpuTypesInput: GpuTypeFilter) {
              gpuTypes(input: $gpuTypesInput) {
                lowestPrice(input: $lowestPriceInput) {
                  minimumBidPrice
                  uninterruptablePrice
                  minVcpu
                  minMemory
                  stockStatus
                  compliance
                  maxUnreservedGpuCount
                  availableGpuCounts
                  __typename
                }
                id
                displayName
                memoryInGb
                securePrice
                communityPrice
                oneMonthPrice
                oneWeekPrice
                threeMonthPrice
                sixMonthPrice
                oneYearPrice
                secureSpotPrice
                __typename
              }
            }
            """,
            GraphQLField.VARIABLES: {
                "gpuTypesInput": {"id": gpu_id},
                "lowestPriceInput": lowest_price_input
            }
        }
    else:
        lowest_price_input = {
            "gpuCount": 1,
            "minMemoryInGb": memory_gb,
            "minVcpuCount": 2,
            "secureCloud": False,
            "minDisk": 0,
            "minDownload": 400,
            "minUpload": 400,
            "supportPublicIp": False
        }
        lowest_price_input = {k: v for k, v in lowest_price_input.items() if v is not None}
        
        query_info = {
            GraphQLField.OPERATION_NAME: GraphQLOperation.COMMUNITY_GPU_TYPES,
            GraphQLField.QUERY: """
            query CommunityGpuTypes($lowestPriceInput: GpuLowestPriceInput, $gpuTypesInput: GpuTypeFilter) {
                gpuTypes(input: $gpuTypesInput) {
                    lowestPrice(input: $lowestPriceInput) {
                        minimumBidPrice
                        uninterruptablePrice
                        minVcpu
                        minMemory
                        stockStatus
                        maxUnreservedGpuCount
                        availableGpuCounts
                        __typename
                    }
                    id
                    displayName
                    memoryInGb
                    communityPrice
                    communitySpotPrice
                    __typename
                }
            }
            """,
            GraphQLField.VARIABLES: {
                "gpuTypesInput": {"id": gpu_id},
                "lowestPriceInput": lowest_price_input
            }
        }
    
    headers = {
        HTTPHeader.CONTENT_TYPE: ContentType.APPLICATION_JSON,
        HTTPHeader.AUTHORIZATION: f"{HTTPHeader.BEARER_PREFIX}{api_key}",
    }

    try:
        response = requests.post(
            RunPodConstants.RUNPOD_API_URL,
            headers=headers,
            json=query_info,
            timeout=15,
        )
        response.raise_for_status()

        data = response.json()

        if GraphQLField.ERRORS in data:
            error_message = data[GraphQLField.ERRORS][0]["message"]
            logger.error("RunPod GraphQL API error: %s", error_message)
            raise ValueError(f"RunPod GraphQL API error: {error_message}")

        gpu_types = data.get(GraphQLField.DATA, {}).get("gpuTypes", [])
        if not gpu_types:
            raise ValueError(f"GPU type '{gpu_id}' not found in detailed query response")

        gpu = gpu_types[0]
        lowest_price = gpu.get("lowestPrice", {})

        # Use maxUnreservedGpuCount from lowestPrice as the max_gpu_count constraint
        max_unreserved_gpu_count = lowest_price.get("maxUnreservedGpuCount")
        
        # Build cloud-specific response
        if is_secure:
            details = replace(
                basic_gpu,
                secure_price=gpu.get("securePrice"),
                max_gpu_count=max_unreserved_gpu_count or 0,
                stock_status=lowest_price.get("stockStatus") or "Unknown",
                max_unreserved_gpu_count=max_unreserved_gpu_count,
                available_gpu_counts=lowest_price.get("availableGpuCounts", []),
                hourly_rate=gpu.get("securePrice") or 0,
                one_month_price=gpu.get("oneMonthPrice"),
                one_week_price=gpu.get("oneWeekPrice"),
                three_month_price=gpu.get("threeMonthPrice"),
                six_month_price=gpu.get("sixMonthPrice"),
                one_year_price=gpu.get("oneYearPrice"),
                secure_spot_price=gpu.get("secureSpotPrice"),
            )
        else:
            details = replace(
                basic_gpu,
                max_gpu_count=max_unreserved_gpu_count or 0,
                stock_status=lowest_price.get("stockStatus") or "Unknown",
                max_unreserved_gpu_count=max_unreserved_gpu_count,
                available_gpu_counts=lowest_price.get("availableGpuCounts", []),
                hourly_rate=gpu.get("communityPrice") or 0,
                community_spot_price=gpu.get("communitySpotPrice"),
            )

        logger.info(f"Fetched GPU details for {gpu_id} ({cloud_type}) from RunPod API")
        return details

    except Exception as exc:  # pylint: disable=broad-except
        logger.error(f"Failed to fetch GPU details from RunPod API: {exc}")
        raise ValueError(f"Failed to fetch GPU details from RunPod API: {exc}")


class RunPodAPIClient:
    """Low-level client for RunPod GraphQL and SDK interactions."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        docker_wrapper_factory: Optional[Callable[[str, bool], str]] = None,
    ):
        """Initialize the API client with authentication and optional Docker wrapper."""
        self.api_key = api_key or settings.runpod_api_key
        if not self.api_key:
            raise ValueError("RunPod API key is required")

        self._docker_wrapper_factory = docker_wrapper_factory
        self._rest_headers = {
            HTTPHeader.AUTHORIZATION: f"{HTTPHeader.BEARER_PREFIX}{self.api_key}",
            HTTPHeader.CONTENT_TYPE: ContentType.APPLICATION_JSON,
        }
        logger.info("Initialized RunPod API client")

    def _append_server_public_key(self, env_dict: Dict[str, str]) -> None:
        """Append controller-wide public SSH key to the PUBLIC_KEY env variable."""
        # Read public key from mounted file (derived from private key path)
        public_key_path = RunPodConstants.SSH_PUBLIC_KEY_PATH
        if not os.path.exists(public_key_path):
            return
        
        try:
            with open(public_key_path, "r", encoding="utf-8") as f:
                server_key = f.read().strip()
        except Exception as e:
            logger.warning("Failed to read public SSH key from %s: %s", public_key_path, e)
            return
        
        if not server_key:
            return

        existing_keys: List[str] = []
        existing_value = env_dict.get("PUBLIC_KEY")

        if existing_value:
            existing_keys.extend(
                [
                    key
                    for key in (line.strip() for line in existing_value.split("\n"))
                    if key
                ]
            )

        server_key_clean = server_key.strip()
        if server_key_clean and server_key_clean not in existing_keys:
            existing_keys.append(server_key_clean)

        if existing_keys:
            env_dict["PUBLIC_KEY"] = "\n".join(existing_keys)

    def _resolve_gpu_type_id(self, gpu_type: str) -> Optional[str]:
        """Resolve GPU type string to RunPod GPU type ID."""
        try:
            gpus = fetch_runpod_gpu_types()
            token = gpu_type.replace("RTX", "").strip() or gpu_type
            for gpu in gpus:
                name = gpu.name or gpu.id or ""
                if gpu_type.lower() in name.lower() or (token and token in name):
                    return gpu.id
            for gpu in gpus:
                if gpu.id == gpu_type:
                    return gpu.id
        except Exception as exc:  # pylint: disable=broad-except
            logger.warning("Failed to resolve GPU type id for '%s': %s", gpu_type, exc)
        return None

    @staticmethod
    def _map_status(runpod_status: str) -> str:
        """Simplified status mapper for RunPod -> PodStatus."""
        status = runpod_status.upper()
        mapping = {
            "CREATED": PodStatus.CREATING.value,
            "EXITED": PodStatus.STOPPED.value,
            "TERMINATED": PodStatus.DELETED.value,
        }
        if status in mapping:
            return mapping[status]
        for s in PodStatus:
            if s.name.upper() == status:
                return s.value
        logger.warning("Unknown RunPod status '%s', defaulting to 'CREATING'", runpod_status)
        return PodStatus.CREATING.value

    @staticmethod
    def _parse_env_vars(env_list: Any) -> Dict[str, Any]:
        """Parse environment variables from RunPod API format to dictionary."""
        if isinstance(env_list, dict):
            return env_list
        if isinstance(env_list, list):
            env_dict: Dict[str, Any] = {}
            for env_var in env_list:
                if isinstance(env_var, str) and "=" in env_var:
                    key, value = env_var.split("=", 1)
                    env_dict[key] = value
                elif (
                    isinstance(env_var, dict)
                    and "key" in env_var
                    and "value" in env_var
                ):
                    env_dict[env_var["key"]] = env_var["value"]
            return env_dict
        return {}

    def health_check(self) -> bool:
        """Check if the RunPod API is accessible and credentials are valid."""
        try:
            payload = {
                GraphQLField.QUERY: "query { myself { id } }",
            }
            r = requests.post(
                RUNPOD_GRAPHQL_URL,
                json=payload,
                headers=self._rest_headers,
                timeout=10,
            )
            r.raise_for_status()
            data = r.json()
            if data.get(GraphQLField.ERRORS):
                return False
            return bool(data.get(GraphQLField.DATA, {}).get("myself", {}).get("id"))
        except Exception as exc:  # pylint: disable=broad-except
            logger.warning("RunPod health check failed: %s", exc)
            return False

    def create_pod(
        self,
        image: str,
        gpu_type: str = "RTX4090",
        env_vars: Optional[Dict[str, str]] = None,
        name: Optional[str] = None,
        compute_type: ComputeType = ComputeType.GPU,
        cpu_instance_id: Optional[str] = None,
        cpu_options: Optional[CPUOptions] = None,
        disk_size_gb: Optional[int] = None,
        volume_gb: Optional[int] = None,
        volume_mount_path: str = FilePath.WORKSPACE_DIR,
        gpu_count: Optional[int] = None,
        cloud_type: CloudType = CloudType.COMMUNITY,
        docker_command: Optional[str] = None,
        ports: Optional[str] = None,
        num_cpus: Optional[int] = None,
        memory_gb: Optional[float] = None,
        network_volume_id: Optional[str] = None,
        global_networking: bool = False,
        **kwargs: Any,
    ) -> PodCreateResponse:
        """
        Create a new pod (GPU or CPU) using RunPod's GraphQL and REST APIs.
        
        The docker_command is always constructed internally based on container_entrypoint
        or uses a default wrapper. It should not be passed from external callers.
        
        Args:
            image: Docker image to use
            gpu_type: GPU type (RTX4090, RTX3090, etc.) - required for GPU pods
            env_vars: Environment variables to set in the pod
            name: Optional pod name (auto-generated if not provided)
            compute_type: Compute resource type ("GPU" or "CPU")
            cpu_instance_id: RunPod CPU instance ID (required for CPU pods)
            cpu_options: Additional CPU option metadata (pricing, flavor info)
            disk_size_gb: Container disk size in GB
            volume_gb: Volume size in GB
            volume_mount_path: Volume mount path (default: /workspace)
            gpu_count: Number of GPUs (default: 1 for GPU, 0 for CPU)
            cloud_type: Cloud type ("COMMUNITY" or "SECURE")
            docker_command: INTERNAL ONLY - Docker command (constructed internally, do not pass)
            ports: Port mappings (e.g., "22/tcp,8888/http")
            num_cpus: Minimum number of vCPUs (for GPU pods only, min: 1)
            memory_gb: Minimum memory in GB (for GPU pods only, min: 32)
            network_volume_id: Attach existing network volume (replaces pod volume when set)
            global_networking: Enable private DNS (<pod_id>.runpod.internal)
            **kwargs: Additional parameters (use with caution)
            
        Returns:
            Dict containing pod_id, status, and other metadata
            
        Raises:
            ValueError: If required parameters are missing or invalid
        """
        # Convert CPUOptions to dict if it's a model, otherwise use empty dict
        cpu_options_dict = cpu_options.model_dump(exclude_none=True) if isinstance(cpu_options, CPUOptions) else (cpu_options or {})

        gpu_config: Dict[str, Any] = {}
        gpu_type_id: Optional[str] = None

        if compute_type == ComputeType.GPU:
            try:
                gpu_types_list = fetch_runpod_gpu_types()
                gpu_info = next(
                    (g for g in gpu_types_list if g.id == gpu_type or g.name == gpu_type),
                    None,
                )

                if gpu_info:
                    if cloud_type == CloudType.SECURE and gpu_info.secure_price:
                        hourly_rate = gpu_info.secure_price
                    elif gpu_info.community_price:
                        hourly_rate = gpu_info.community_price
                    else:
                        hourly_rate = gpu_info.hourly_rate

                    gpu_config = {
                        "gpu_count": 1,
                        "hourly_rate": hourly_rate,
                        "memory_gb": gpu_info.memory_gb,
                    }
                    logger.info(
                        "Using real-time pricing for %s (%s): $%s/hr",
                        gpu_type,
                        cloud_type,
                        hourly_rate,
                    )
            except Exception as exc:  # pylint: disable=broad-except
                logger.warning("Failed to fetch real-time pricing, using settings: %s", exc)
                raise ValueError(f"Unsupported GPU type: {gpu_type}") from exc

            gpu_type_id = self._resolve_gpu_type_id(gpu_type)
            if not gpu_type_id:
                raise ValueError(f"Unable to resolve GPU type id for '{gpu_type}'.")
        else:
            # For CPU pods, gpu_type_id is not needed
            gpu_type_id = None

        env_dict = dict(env_vars or {})
        name = name or f"hub-job-{int(time.time())}"
        container_disk_in_gb = disk_size_gb if disk_size_gb is not None else 20
        volume_in_gb = volume_gb if volume_gb is not None else 20
        cpu_volume_in_gb = None if network_volume_id else volume_in_gb
        gpu_count_override = gpu_count

        job_id = str(uuid.uuid4())

        self._append_server_public_key(env_dict)

        logger.info(
            "Creating RunPod pod with image: %s, compute_type: %s",
            image,
            compute_type,
        )

        env_vars_list = [{"key": k, "value": v} for k, v in env_dict.items()]

        if not docker_command and self._docker_wrapper_factory:
            is_workspace = env_dict.get(EnvVar.WORKSPACE_MODE) == DefaultValue.TRUE
            generic_job_script = """{
                    if [ -f /entrypoint.sh ]; then
                        /entrypoint.sh
                    elif [ -f /app/entrypoint.sh ]; then
                        /app/entrypoint.sh
                    else
                        echo "No entrypoint found"
                    fi
                } 2>&1 | tee -a $LOG_FILE || EXIT_CODE=$?"""
            docker_command = self._docker_wrapper_factory(
                generic_job_script, is_workspace=is_workspace
            )

        if compute_type == ComputeType.CPU:
            if not cpu_instance_id:
                raise ValueError("cpu_instance_id is required for CPU pods")

            return self._create_cpu_pod(
                image=image,
                name=name,
                env_dict=env_dict,
                cloud_type=cloud_type,
                cpu_instance_id=cpu_instance_id,
                cpu_options=cpu_options_dict,
                docker_command=docker_command,
                container_disk_in_gb=container_disk_in_gb,
                volume_in_gb=cpu_volume_in_gb,
                volume_mount_path=volume_mount_path,
                ports=ports,
                job_id=job_id,
                network_volume_id=network_volume_id,
                global_networking=global_networking,
            )

        pod_input = {
            "name": name,
            "imageName": image,
            "gpuTypeId": gpu_type_id,
            "cloudType": cloud_type,
            "gpuCount": gpu_count_override or gpu_config["gpu_count"],
            "volumeInGb": volume_in_gb,
            "containerDiskInGb": container_disk_in_gb,
            "volumeMountPath": volume_mount_path,
            "env": env_vars_list,
            "dockerArgs": docker_command,
            "startSsh": True,
            "supportPublicIp": True,
            "allowedCudaVersions": ["12.8", "12.7", "12.6", "12.5"]
        }
        
        if num_cpus is not None:
            pod_input["minVcpuCount"] = max(6, int(num_cpus))
        if memory_gb is not None:
            pod_input["minMemoryInGb"] = max(32, int(memory_gb))

        if ports:
            pod_input["ports"] = ports
            logger.info("Adding ports to pod: %s", ports)
        else:
            logger.info("No ports specified")

        pod_input = {k: v for k, v in pod_input.items() if v is not None}

        logger.info("Final pod input: %s", pod_input)

        url = f"{RunPodConstants.RUNPOD_API_URL}?api_key={self.api_key}"
        graphql_mutation = {
            GraphQLField.QUERY: """
                    mutation podFindAndDeployOnDemand($input: PodFindAndDeployOnDemandInput!) {
                        podFindAndDeployOnDemand(input: $input) {
                            id
                            imageName
                            desiredStatus
                            machine {
                                podHostId
                            }
                        }
                    }
                """,
            GraphQLField.VARIABLES: {"input": pod_input},
        }

        logger.info("Sending GraphQL request to create pod.")

        try:
            response = requests.post(url, json=graphql_mutation)
            response.raise_for_status()
        except requests.RequestException as exc:
            logger.error("Network error during GraphQL request: %s", exc)
            raise Exception(f"Network error: {exc}") from exc

        data = response.json()

        if GraphQLField.ERRORS in data:
            error_message = data[GraphQLField.ERRORS][0]["message"]
            raise Exception(f"GraphQL API error: {error_message}")

        created = data.get(GraphQLField.DATA, {}).get("podFindAndDeployOnDemand")
        if not created or "id" not in created:
            raise Exception(f"No pod data returned from GraphQL API. Response: {data}")

        logger.info("Successfully created pod via GraphQL: %s", created["id"])

        return PodCreateResponse(
            pod_id=created["id"],
            job_id=job_id,
            status=self._map_status(created.get("desiredStatus", "CREATED")),
            image=image,
            gpu_model=gpu_type,
            hourly_rate=gpu_config["hourly_rate"],
            provider_node=(created.get("machine") or {}).get("podHostId"),
            env_vars=env_dict,
            compute_type=ComputeType.GPU,
        )

    def _create_cpu_pod(
        self,
        image: str,
        name: str,
        env_dict: Dict[str, str],
        cloud_type: str,
        cpu_instance_id: str,
        cpu_options: Optional[CPUOptions],
        docker_command: Optional[str],
        container_disk_in_gb: int,
        volume_in_gb: Optional[int],
        volume_mount_path: str,
        ports: Optional[str],
        job_id: str,
        network_volume_id: Optional[str] = None,
        global_networking: bool = False,
    ) -> PodCreateResponse:
        """Internal helper to create CPU-only pods via the REST API."""
        normalized_cloud = cloud_type if cloud_type in {CloudType.SECURE, CloudType.COMMUNITY} else CloudType.SECURE
        if normalized_cloud == CloudType.COMMUNITY:
            # CPU instances are typically Secure-only; fallback with warning
            logger.warning(
                "Requested CPU pod on COMMUNITY cloud; defaulting to SECURE for instance %s",
                cpu_instance_id,
            )
            normalized_cloud = CloudType.SECURE

        # Convert CPUOptions to dict if it's a model
        cpu_options_dict = cpu_options.model_dump(exclude_none=True) if isinstance(cpu_options, CPUOptions) else (cpu_options or {})

        # REST API expects cpuFlavorIds from enum: cpu3c, cpu3g, cpu3m, cpu5c, cpu5g, cpu5m
        rest_flavor_ids = ("cpu3c", "cpu3g", "cpu3m", "cpu5c", "cpu5g", "cpu5m")
        prefix = cpu_instance_id.split("-", 1)[0]
        flavor_id = prefix if prefix in rest_flavor_ids else f"{prefix}c"

        vcpu_count = cpu_options_dict.get("vcpu_count")
        if not vcpu_count:
            try:
                vcpu_count = int(cpu_instance_id.split("-", 2)[1])
            except (IndexError, ValueError, TypeError):
                logger.warning(
                    "Unable to derive vCPU count from cpu_instance_id=%s, defaulting to 2",
                    cpu_instance_id,
                )
                vcpu_count = 2

        docker_start_cmd: Optional[List[str]] = None
        if docker_command:
            docker_start_cmd = ["/bin/bash", "-lc", docker_command]

        rest_payload: Dict[str, Any] = {
            "name": name,
            "imageName": image,
            "computeType": ComputeType.CPU.value,
            "cloudType": normalized_cloud,
            "cpuFlavorIds": [flavor_id],
            "vcpuCount": vcpu_count,
            "cloudType": normalized_cloud,
            "containerDiskInGb": container_disk_in_gb,
            "env": env_dict,
            "supportPublicIp": True,
        }

        if ports:
            if isinstance(ports, str):
                rest_payload["ports"] = [p.strip() for p in ports.split(",") if p.strip()]
            elif isinstance(ports, list):
                rest_payload["ports"] = ports

        if docker_start_cmd:
            rest_payload["dockerStartCmd"] = docker_start_cmd

        if network_volume_id:
            rest_payload["networkVolumeId"] = network_volume_id
            rest_payload["volumeMountPath"] = volume_mount_path
        elif volume_in_gb:
            rest_payload["volumeInGb"] = volume_in_gb
            rest_payload["volumeMountPath"] = volume_mount_path

        if global_networking:
            rest_payload["globalNetworking"] = True

        logger.info("REST payload: %s", rest_payload)
        logger.info("Volume: network_volume_id=%s volume_in_gb=%s mount_path=%s", network_volume_id, volume_in_gb, volume_mount_path)

        url = f"{RUNPOD_REST_URL}/pods"
        headers = self._rest_headers

        logger.info("Sending REST request to create CPU pod.")

        try:
            response = requests.post(url, headers=headers, json=rest_payload, timeout=30)
            if not response.ok:
                msg = f"REST API error ({response.status_code}): {response.text or 'No response body'}"
                logger.error("%s", msg)
                raise Exception(msg)
        except requests.RequestException as exc:
            logger.error("Network error during CPU pod REST request: %s", exc)
            raise Exception(f"Network error: {exc}") from exc

        if response.status_code not in (200, 201):
            logger.error("CPU pod REST API error (%s): %s", response.status_code, response.text)
            raise Exception(
                f"REST API error ({response.status_code}): "
                f"{response.text or 'No response body'}"
            )

        created = response.json()

        pod_id = created.get("id")
        if not pod_id:
            raise Exception(f"No pod data returned from REST API. Response: {created}")

        logger.info("Successfully created CPU pod via REST API: %s", pod_id)

        machine = created.get("machine") or {}
        hourly_rate = (
            created.get("costPerHr")
            or created.get("adjustedCostPerHr")
            or cpu_options_dict.get("secure_price")
            or cpu_options_dict.get("hourly_rate")
            or 0.0
        )
        cpu_description = cpu_options_dict.get("description") or cpu_instance_id

        return PodCreateResponse(
            pod_id=pod_id,
            job_id=job_id,
            status=self._map_status(created.get("desiredStatus") or created.get("status", "CREATED")),
            image=image,
            gpu_model=cpu_description,
            hourly_rate=hourly_rate,
            provider_node=machine.get("podHostId"),
            env_vars=env_dict,
            compute_type=ComputeType.CPU,
            cpu_instance_id=cpu_instance_id,
            cpu_details={
                "vcpu_total": machine.get("vcpuTotal"),
                "cpu_count": machine.get("cpuCount"),
                "memory_total": machine.get("memoryTotal"),
                "flavor_id": created.get("cpuFlavorId") or flavor_id,
                "vcpu_requested": vcpu_count,
                "description": cpu_description,
            },
        )

    def _normalize_ports(self, ports_value: Any) -> List[Dict[str, Any]]:
        """
        Normalize ports from various formats to a list of dictionaries.
        
        Handles:
        - String format: "22/tcp" -> [{"port": "22", "protocol": "tcp"}]
        - List of strings: ["22/tcp", "80/tcp"] -> [{"port": "22", "protocol": "tcp"}, ...]
        - List of dicts: Already in correct format
        - None/empty: Returns empty list
        """
        if not ports_value:
            return []
        
        if isinstance(ports_value, str):
            # Handle string format like "22/tcp"
            if "/" in ports_value:
                port, protocol = ports_value.split("/", 1)
                return [{"port": port, "protocol": protocol}]
            else:
                # Just a port number without protocol
                return [{"port": ports_value, "protocol": "tcp"}]
        
        if isinstance(ports_value, list):
            normalized = []
            for item in ports_value:
                if isinstance(item, dict):
                    # Already a dictionary, use as-is
                    normalized.append(item)
                elif isinstance(item, str):
                    # String format like "22/tcp"
                    if "/" in item:
                        port, protocol = item.split("/", 1)
                        normalized.append({"port": port, "protocol": protocol})
                    else:
                        normalized.append({"port": item, "protocol": "tcp"})
            return normalized
        
        # Fallback: return empty list for unexpected types
        logger.warning(f"Unexpected ports format: {type(ports_value)} - {ports_value}")
        return []

    def get_pod(self, pod_id: str) -> PodInfo:
        """Get pod status and information."""
        try:
            r = requests.get(
                f"{RUNPOD_REST_URL}/pods/{pod_id}",
                headers=self._rest_headers,
                timeout=15,
            )
            r.raise_for_status()
            pod = r.json()
            if not pod:
                raise Exception(f"Pod {pod_id} not found")

            runtime = pod.get("runtime") or {}
            machine = pod.get("machine") or {}
            env_dict = self._parse_env_vars(pod.get("env", []))

            ip_address = (
                pod.get("ipAddress")
                or pod.get("publicIp")
                or pod.get("ip")
                or runtime.get("ipAddress")
                or runtime.get("publicIp")
                or machine.get("ipAddress")
                or machine.get("publicIp")
            )

            # Get ports from various locations and normalize
            ports_value = (
                runtime.get("ports")
                or pod.get("ports")
                or machine.get("ports")
            )
            ports = self._normalize_ports(ports_value)

            compute_type = ComputeType.GPU
            gpu_model = machine.get("gpuDisplayName")
            cpu_details: Optional[Dict[str, Any]] = None
            if not gpu_model:
                compute_type = ComputeType.CPU
                vcpu_total = machine.get("vcpuTotal")
                memory_total = machine.get("memoryTotal")
                cpu_details = {
                    "vcpu_total": vcpu_total,
                    "cpu_count": machine.get("cpuCount"),
                    "memory_total": memory_total,
                }
                gpu_model = f"CPU {vcpu_total} vCPU / {memory_total} MB RAM" if vcpu_total else "CPU Instance"

            return PodInfo(
                pod_id=pod["id"],
                status=self._map_status(pod.get("desiredStatus", "CREATED")),
                provider_node=machine.get("podHostId"),
                gpu_model=gpu_model,
                uptime_seconds=runtime.get("uptimeInSeconds", 0),
                ports=ports,
                ip_address=ip_address,
                image=pod.get("imageName") or pod.get("image"),
                env_vars=env_dict,
                compute_type=compute_type,
                cpu_details=cpu_details,
                cpu_instance_id=None,
            )
        except Exception as exc:  # pylint: disable=broad-except
            raise Exception(f"Failed to get pod status: {exc}") from exc

    def wait_until_running(
        self,
        pod_id: str,
        timeout_sec: int = 600,
        poll_interval_sec: int = 15,
    ) -> PodInfo:
        """Poll get_pod until status is running or timeout."""
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            info = self.get_pod(pod_id)
            if info.status == PodStatus.RUNNING.value:
                return info
            if info.status == PodStatus.STOPPED.value or info.status == PodStatus.DELETED.value:
                raise Exception(f"Pod {pod_id} entered terminal state: {info.status}")
            time.sleep(poll_interval_sec)
        raise TimeoutError(f"Pod {pod_id} did not reach running within {timeout_sec}s")

    def stop_pod(self, pod_id: str) -> PodActionResponse:
        """Stop a running pod."""
        try:
            logger.info("Stopping RunPod pod: %s", pod_id)
            r = requests.post(
                f"{RUNPOD_REST_URL}/pods/{pod_id}/stop",
                headers=self._rest_headers,
                timeout=15,
            )
            r.raise_for_status()
            stopped = r.json()
            return PodActionResponse(
                pod_id=pod_id,
                status=self._map_status((stopped or {}).get("desiredStatus", PodStatus.STOPPED.value)),
            )
        except Exception as exc:  # pylint: disable=broad-except
            raise Exception(f"Failed to stop pod: {exc}") from exc

    def resume_pod(self, pod_id: str, restart_tunnels: bool = False) -> PodResumeResponse:
        """Resume a stopped pod."""
        try:
            logger.info("Resuming RunPod pod: %s", pod_id)
            get_r = requests.get(
                f"{RUNPOD_REST_URL}/pods/{pod_id}",
                headers=self._rest_headers,
                timeout=15,
            )
            get_r.raise_for_status()
            pod_info = get_r.json()
            if not pod_info:
                raise Exception(f"Pod {pod_id} not found")

            machine = pod_info.get("machine", {}) if isinstance(pod_info, dict) else {}
            gpu_count = machine.get("gpuCount", 1)
            compute_type = ComputeType.GPU if gpu_count else ComputeType.CPU
            r = requests.post(
                f"{RUNPOD_REST_URL}/pods/{pod_id}/start",
                headers=self._rest_headers,
                timeout=15,
            )
            r.raise_for_status()
            resumed = r.json()
            logger.info("Successfully resumed pod %s", pod_id)
            return PodResumeResponse(
                pod_id=pod_id,
                status=self._map_status((resumed or {}).get("desiredStatus", PodStatus.RUNNING.value)),
                needs_tunnel_restart=restart_tunnels,
                compute_type=compute_type,
            )
        except Exception as exc:  # pylint: disable=broad-except
            raise Exception(f"Failed to resume pod: {exc}") from exc

    def delete_pod(self, pod_id: str) -> bool:
        """Delete/terminate a pod."""
        try:
            logger.info("Terminating RunPod pod: %s", pod_id)
            r = requests.delete(
                f"{RUNPOD_REST_URL}/pods/{pod_id}",
                headers=self._rest_headers,
                timeout=15,
            )
            r.raise_for_status()
            return True
        except Exception as exc:  # pylint: disable=broad-except
            message = str(exc).lower()
            if "not found" in message:
                logger.info("Pod %s already terminated or missing", pod_id)
                return True
            raise Exception(f"Failed to terminate pod: {exc}") from exc


