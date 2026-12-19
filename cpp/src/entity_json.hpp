// JSON serializers equal to dataclasses.asdict for the evaluation entities, and inverses.
// Tuples become arrays, None becomes null. Evaluation.reached_tasks is exported as sorted arrays
// (asdict would keep frozensets, which json.dumps cannot serialize). The Python-only
// Evaluation.evaluation_context field is not represented in C++ and is omitted; from_json ignores it.
// Json cannot distinguish Python int 0 from 0.0 where Python happens to produce an int
// (comm_violation / objectives[0] when the Python sum() was over an empty iterable): C++ always emits floats.
#pragma once
#include "json.hpp"
#include "solution.hpp"
#include "types.hpp"

namespace top_icc {

Json to_json(const MotionPiece& v);
Json to_json(const State& v);
Json to_json(const AgentTrajectory& v);
Json to_json(const Visit& v);
Json to_json(const Route& v);
Json to_json(const Routes& v);
Json to_json(const RouteEdit& v);
Json to_json(const CandidateImpact& v);
Json to_json(const RouteTimeline& v);
Json to_json(const TimingImpact& v);
Json to_json(const VisitSlack& v);
Json to_json(const ContactInterval& v);
Json to_json(const ContactRecord& v);
Json to_json(const PairContactIndex& v);
Json to_json(const ContactWitness& v);
Json to_json(const ContactSlack& v);
Json to_json(const ClockCheckpoint& v);
Json to_json(const Bottleneck& v);
Json to_json(const IndirectUpdate& v);
Json to_json(const CommunicationResult& v);
Json to_json(const RepairWitness& v);
Json to_json(const RepairContext& v);
Json to_json(const FirstVisitor& v);
Json to_json(const Evaluation& v);

MotionPiece motion_piece_from_json(const Json& j);
State state_from_json(const Json& j);
TrajectoryPtr trajectory_from_json(const Json& j);
Visit visit_from_json(const Json& j);
Route route_from_json(const Json& j);
Routes routes_from_json(const Json& j);  // Solution(routes_from_json(j)) rebuilds a candidate
std::shared_ptr<const CandidateImpact> candidate_impact_from_json(const Json& j);  // null JSON -> nullptr
std::shared_ptr<const CommunicationResult> communication_from_json(const Json& j);  // null JSON -> nullptr
EvaluationPtr evaluation_from_json(const Json& j);

}  // namespace top_icc
