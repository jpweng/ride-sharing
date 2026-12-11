# Alerts by email when an outside service the site depends on keeps failing
# (docs/outside-services.md). The app logs one line per failure
# (backend/upstream.py), e.g.
#
#   upstream_failure service=geoadmin source=check status=503
#
# For each service, a metric filter counts these lines in the app's log and
# an alarm on that count emails alert_email, through the topic of the
# site-down alarm (monitoring.tf). Off while alert_email is empty.
#
# A period without a line has no data, which counts as "not failing": the
# alarm then tells that the failures stopped, also when the whole site is
# down (the site-down alarm's business).

locals {
  # Every service, by its name in the log lines, with how its failures are
  # counted. backend/tests/test_upstream.py checks this list against
  # backend/upstream.py.
  upstream_services = {
    transport_opendata = "checked"
    ojp                = "hourly"
    geoadmin           = "checked"
    nominatim          = "checked"
    osm_tiles          = "checked"
    unpkg              = "checked"
    google_sign_in     = "checked"
    apple_sign_in      = "checked"
    osrm               = "checked"
    places             = "checked"
    ses                = "traffic"
    s3                 = "traffic"
  }

  # The alarm goes off when `failing` of the last `periods` periods (of
  # `period` seconds) have a failure.
  #   checked: asked every five minutes. Three periods out of four, not three
  #     in a row: the checks run a little more than five minutes apart, so a
  #     period now and then has none, and must not look like a recovery.
  #   hourly: asked once an hour (the ticket price service).
  #   traffic: no check, only the site's own calls (emails, photos), which
  #     are few: any failure is told. It turns back to "OK" by itself, which
  #     says nothing, so that isn't emailed.
  upstream_alarms = {
    checked = { period = 300, periods = 4, failing = 3 }
    hourly  = { period = 3600, periods = 3, failing = 2 }
    traffic = { period = 900, periods = 1, failing = 1 }
  }

  upstream_watched = local.monitoring_enabled ? local.upstream_services : {}
}

resource "aws_cloudwatch_log_metric_filter" "upstream_failure" {
  for_each = local.upstream_watched

  name           = "${var.project}-upstream-failure-${each.key}"
  log_group_name = aws_cloudwatch_log_group.app.name
  # An exact phrase: up to "source=", so that a service's name only matches
  # itself.
  pattern = "\"upstream_failure service=${each.key} source=\""

  metric_transformation {
    namespace = "${var.project}/upstream"
    name      = "failures-${each.key}"
    value     = "1"
    unit      = "Count"
  }
}

resource "aws_cloudwatch_metric_alarm" "upstream_failure" {
  for_each = local.upstream_watched

  alarm_name        = "${var.project}-upstream-${each.key}"
  alarm_description = "The outside service \"${each.key}\" keeps failing (${local.upstream_alarms[each.value].failing} of the last ${local.upstream_alarms[each.value].periods} periods of ${local.upstream_alarms[each.value].period / 60} minutes). Its lines: \"upstream_failure service=${each.key}\" in the app stream of the log group ${aws_cloudwatch_log_group.app.name}. See docs/outside-services.md."

  namespace   = aws_cloudwatch_log_metric_filter.upstream_failure[each.key].metric_transformation[0].namespace
  metric_name = aws_cloudwatch_log_metric_filter.upstream_failure[each.key].metric_transformation[0].name
  statistic   = "Sum"

  period              = local.upstream_alarms[each.value].period
  evaluation_periods  = local.upstream_alarms[each.value].periods
  datapoints_to_alarm = local.upstream_alarms[each.value].failing
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"

  alarm_actions = [aws_sns_topic.alerts[0].arn]
  ok_actions    = each.value == "traffic" ? [] : [aws_sns_topic.alerts[0].arn]
}

# The checks themselves. Each round of them ends with a line in the log,
# whatever it found (upstream.run_round):
#
#   upstream_checks_done round=12 failed=0
#
# Half an hour without one, and the alarm goes off: the app is down or
# stuck, or the checks are switched off (UPSTREAM_CHECKS). The alarms above
# then only see the site's own calls, and nothing of the services the
# browsers call. Here no line is the failure, so missing data is "breaching".
resource "aws_cloudwatch_log_metric_filter" "upstream_checks_done" {
  count = local.monitoring_enabled ? 1 : 0

  name           = "${var.project}-upstream-checks-done"
  log_group_name = aws_cloudwatch_log_group.app.name
  pattern        = "\"upstream_checks_done round=\""

  metric_transformation {
    namespace = "${var.project}/upstream"
    name      = "checks-done"
    value     = "1"
    unit      = "Count"
  }
}

resource "aws_cloudwatch_metric_alarm" "upstream_checks_stopped" {
  count = local.monitoring_enabled ? 1 : 0

  alarm_name        = "${var.project}-upstream-checks-stopped"
  alarm_description = "The checks of the outside services haven't run for half an hour: the app is down or stuck, or UPSTREAM_CHECKS is off. Until they run again, the other upstream alarms only see the site's own calls. Their lines: \"upstream_checks_done\" in the app stream of the log group ${aws_cloudwatch_log_group.app.name}. See docs/outside-services.md."

  namespace   = aws_cloudwatch_log_metric_filter.upstream_checks_done[0].metric_transformation[0].namespace
  metric_name = aws_cloudwatch_log_metric_filter.upstream_checks_done[0].metric_transformation[0].name
  statistic   = "Sum"

  # The checks run every five minutes: about three rounds a period.
  period              = 900
  evaluation_periods  = 2
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"

  alarm_actions = [aws_sns_topic.alerts[0].arn]
  ok_actions    = [aws_sns_topic.alerts[0].arn]
}
