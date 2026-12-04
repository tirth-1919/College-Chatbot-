from app.tasks.celery_app import celery_app


EXPECTED_TASK_MODULES = {
    "app.tasks.crawler_tasks",
    "app.tasks.document_tasks",
    "app.tasks.session_tasks",
    "app.tasks.conversation_summary_tasks",
    "app.tasks.answer_quality_tasks",
    "app.tasks.knowledge_gap_report_tasks",
    "app.tasks.knowledge_tasks",
    "app.tasks.website_reindex_tasks",
    "app.tasks.monthly_health_report_tasks",
    "app.tasks.faq_draft_tasks",
}

EXPECTED_TASK_NAMES = {
    "app.tasks.crawler_tasks.run_website_crawl_job",
    "app.tasks.document_tasks.process_pdf_document_task",
    "app.tasks.session_tasks.archive_inactive_sessions_task",
    "app.tasks.conversation_summary_tasks.generate_conversation_summary_task",
    "app.tasks.answer_quality_tasks.evaluate_answer_quality_task",
    "app.tasks.knowledge_gap_report_tasks.send_weekly_knowledge_gap_reports_task",
    "app.tasks.knowledge_tasks.process_website_knowledge_task",
    "app.tasks.knowledge_tasks.process_document_knowledge_task",
    "app.tasks.website_reindex_tasks.schedule_due_website_crawls_task",
    "app.tasks.monthly_health_report_tasks.send_monthly_health_reports_task",
    "app.tasks.faq_draft_tasks.create_weekly_verified_faq_drafts_task",
}


def test_worker_includes_all_expected_task_modules():
    assert EXPECTED_TASK_MODULES <= set(celery_app.conf.include)


def test_worker_registers_all_expected_tasks():
    celery_app.loader.import_default_modules()

    assert EXPECTED_TASK_NAMES <= set(celery_app.tasks)
