"""RAG tool: answers the customer's question from the knowledge base, or asks for a person."""

from app import rag
from app.graph.state import CallState, Update, agent_line
from app.graph.steps import continue_call, hand_off


def rag_tool(state: CallState) -> Update:
    question = state["rag_query"] or ""
    result = rag.answer_question(question, state["customer_language"])
    if result.answered:
        # The customer's choice and details were saved before, so the call continues from there.
        update = continue_call(state, after_answer=True)
    else:
        update = hand_off(
            f"No confirmed answer was found for: {question}",
            f"Find the answer, then call the customer: {question}",
            keep_confirmed=True,
        )
    return {
        **update,
        "rag_answer": result.model_dump(mode="json"),
        "conversation_history": [
            agent_line(result.answer),
            *update.get("conversation_history", []),
        ],
    }
