import 'package:agonez/src/api/context_models.dart';
import 'package:agonez/src/workout/duration_format.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('a workout reads in minutes, then in hours and minutes', () {
    expect(formatWorkoutDuration(const Duration(minutes: 59)), '59 min');
    expect(formatWorkoutDuration(const Duration(minutes: 60)), '1 h');
    expect(formatWorkoutDuration(const Duration(minutes: 70)), '1 h 10 min');
    expect(
      formatWorkoutDuration(const Duration(hours: 2, minutes: 5)),
      '2 h 5 min',
    );
  });

  test('seconds round to the nearest minute, but never to none', () {
    expect(
      formatWorkoutDuration(const Duration(seconds: 59 * 60 + 11)),
      '59 min',
    );
    expect(formatWorkoutDuration(const Duration(seconds: 59 * 60 + 40)), '1 h');
    expect(formatWorkoutDuration(const Duration(seconds: 20)), '1 min');
    expect(formatWorkoutDuration(Duration.zero), '0 min');
  });

  RecentWorkout recent(Map<String, Object?> extra) => RecentWorkout.fromJson({
    'session_id': 781,
    'workout_unit_name': 'LOWER',
    'completed_at': '2026-12-01T17:58:02.551570Z',
    'performed_sets': 23,
    'prescribed_sets': 23,
    'skipped_sets': 0,
    ...extra,
  });

  test('a recent workout knows how long it took', () {
    final workout = recent({'started_at': '2026-12-01T16:58:50.698787Z'});

    expect(
      workout.duration,
      const Duration(
        minutes: 59,
        seconds: 11,
        milliseconds: 852,
        microseconds: 783,
      ),
    );
    expect(
      RecentWorkout.fromJson(workout.toJson()).startedAt,
      workout.startedAt,
    );
  });

  test('one without a start, or with one after its end, has no duration', () {
    expect(recent({}).duration, isNull);
    expect(recent({'started_at': null}).duration, isNull);
    expect(recent({'started_at': '2026-12-01T18:30:00Z'}).duration, isNull);
  });
}
