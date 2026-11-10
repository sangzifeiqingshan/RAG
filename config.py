#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Author  : Vincent
@Time    : 2026/7/9 21:39
@File    : config.py
@Function :
"""
import os
from dataclasses import dataclass


@dataclass
class Config(object):
    bge_m3 = "/Users/chan/projects/Itcast_qa_system/rag_qa/models/bge-m3"
    bge_reranker = "/Users/chan/projects/Itcast_qa_system/rag_qa/models/bge-reranker-v2-m3"

    # MYSQL configure
    host = "localhost"
    user = "root"
    password = "12345678"
    database = "agentic_rag"

    # Redis 配置
    redis_host = "localhost"
    redis_port = 6379
    redis_password = 1234
    db = 0

    # Milvus 配置
    milvus_host = "localhost"
    milvus_port = 19530
    database_name = "agentic_rag"
    collection_name = "edurag"

    # LLM
    model = "qwen3-max"
    dashscope_api_key = os.getenv("DASHSCOPE_API_KEY")
    dashscope_base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
