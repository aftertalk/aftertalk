CREATE INDEX "action_items_quote_idx" ON "app"."action_items" USING btree ("quote_id");--> statement-breakpoint
CREATE INDEX "analyses_job_idx" ON "app"."analyses" USING btree ("job_id");--> statement-breakpoint
CREATE INDEX "analyses_template_idx" ON "app"."analyses" USING btree ("template_id");--> statement-breakpoint
CREATE INDEX "calls_manual_category_idx" ON "app"."calls" USING btree ("manual_category_id");