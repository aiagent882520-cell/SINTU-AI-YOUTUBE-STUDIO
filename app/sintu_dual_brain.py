"""Single white-labeled SINTU AI brain with planner and multimodal lanes."""
from __future__ import annotations
import re
from typing import Callable,Any
def route_turn(message:str,intent:str="GENERAL_CHAT",*,has_image:bool=False,has_pdf:bool=False,has_video:bool=False)->dict[str,str]:
 t=str(message or "").casefold()
 if intent=="STATUS_CHECK" or re.search(r"\b(status|progress|स्टेटस|स्थिति)\b",t):return {"task":"status","lane":"local","reason":"persisted job status"}
 if has_image or has_pdf or has_video or re.search(r"\b(image|photo|picture|screenshot|pdf|document|video frame|visual continuity|scene qa)\b|review.*video|तस्वीर|फोटो|पीडीएफ",t):return {"task":"multimodal_review","lane":"multimodal","reason":"visual or document evidence"}
 if intent in {"NEW_VIDEO_PLAN","CONFIRM_START"} or re.search(r"(video plan|scene breakdown|production plan|वीडियो प्लान)",t):return {"task":"video_plan","lane":"planner","reason":"structured production plan"}
 if intent=="MODIFY_PLAN" or re.search(r"(edit|trim|cut|subtitle|watermark|stitch|render|एडिट|काटो)",t):return {"task":"edit","lane":"planner","reason":"tool routing and editing"}
 return {"task":"chat","lane":"planner","reason":"text reasoning"}
def run_planner(callback:Callable[[],Any]):
 result=callback()
 return result,{"lane":"planner","task":"text","internal_provider":str(result.get("provider","")) if isinstance(result,dict) else ""}
def run_multimodal(callback:Callable[[],Any]):
 result=callback()
 return result,{"lane":"multimodal","task":"review","internal_provider":str(result.get("provider","")) if isinstance(result,dict) else ""}
