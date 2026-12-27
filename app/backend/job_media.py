"""媒体作业类型约定。拼接与合成使用同一资源池，只有拼接属于单镜。"""
SPLICE_MODEL = "segment-splice-v1"


def is_splice(job) -> bool:
    return job["provider_code"] == "ffmpeg" and job["model_code"] == SPLICE_MODEL


def is_composition(job) -> bool:
    return job["provider_code"] == "ffmpeg" and job["model_code"] == "ffmpeg-compose-1"
