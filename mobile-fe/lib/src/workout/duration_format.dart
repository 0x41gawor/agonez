import 'dart:math' as math;

/// A workout's length as the athlete reads it: "59 min", "1 h 10 min".
String formatWorkoutDuration(Duration value) {
  // To the nearest minute, but never 0 for a workout that took any time.
  final seconds = value.inSeconds;
  final minutes = seconds <= 0 ? 0 : math.max(1, (seconds / 60).round());
  if (minutes < 60) return '$minutes min';
  final hours = minutes ~/ 60;
  final rest = minutes % 60;
  return rest == 0 ? '$hours h' : '$hours h $rest min';
}
