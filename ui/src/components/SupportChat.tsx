import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Bot, MessageCircle, Send, Trash2, X } from 'lucide-react'
import { api, type SupportRole, type UserRole } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import './SupportChat.css'

interface ChatMessage {
  role: 'user' | 'assistant'
  content: string
}

const quickPrompts = [
  'Where is my order?',
  'I need rider help',
  'Tell me about restaurants and menus',
]

function supportRole(role: UserRole | null): SupportRole {
  if (role === 'customer' || role === 'rider') return role
  if (role === 'restaurant' || role === 'admin') return 'owner'
  return null
}

export function SupportChat() {
  const { role } = useAuth()
  const [open, setOpen] = useState(false)
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const messageListRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (open && messageListRef.current) {
      messageListRef.current.scrollTop = messageListRef.current.scrollHeight
    }
  }, [messages, loading, open])

  const sendMessage = async (content: string) => {
    const message = content.trim()
    if (!message || loading) return

    const history = messages.slice(-20)
    setMessages((current) => [...current, { role: 'user', content: message }])
    setInput('')
    setError(null)
    setLoading(true)
    try {
      const response = await api.support.chat({
        message,
        role: supportRole(role),
        order_id: null,
        history,
      })
      setMessages((current) => [...current, { role: 'assistant', content: response.reply }])
    } catch (sendError) {
      setError(sendError instanceof Error ? sendError.message : 'AI support could not respond.')
    } finally {
      setLoading(false)
    }
  }

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    void sendMessage(input)
  }

  const clearChat = () => {
    setMessages([])
    setError(null)
  }

  return (
    <div className="support-chat">
      {open && (
        <section aria-label="AI Support chat" className="support-panel">
          <header className="support-header">
            <span className="support-avatar"><Bot size={19} /></span>
            <div className="support-heading">
              <strong>AI Support</strong>
              <span>Tomato Live assistant</span>
            </div>
            <button
              aria-label="Clear chat history"
              className="support-header-button"
              disabled={loading}
              onClick={clearChat}
              title="Clear chat history"
              type="button"
            >
              <Trash2 size={16} />
            </button>
            <button
              aria-label="Close AI Support"
              className="support-header-button"
              onClick={() => setOpen(false)}
              type="button"
            >
              <X size={18} />
            </button>
          </header>

          <div aria-live="polite" className="support-messages" ref={messageListRef}>
            {messages.length === 0 ? (
              <div className="support-welcome">
                <span className="support-welcome-icon"><MessageCircle size={20} /></span>
                <strong>How can we help?</strong>
                <p>Ask about tracking, delivery, restaurants, menus, or refunds.</p>
                <div className="support-prompts">
                  {quickPrompts.map((prompt) => (
                    <button
                      className="support-prompt"
                      disabled={loading}
                      key={prompt}
                      onClick={() => void sendMessage(prompt)}
                      type="button"
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              messages.map((message, index) => (
                <div
                  className={`support-message ${message.role}`}
                  key={`${index}-${message.role}`}
                >
                  {message.content}
                </div>
              ))
            )}
            {loading && (
              <div aria-label="AI is responding" className="support-message assistant support-typing">
                <span /><span /><span />
              </div>
            )}
          </div>

          {error && <div className="support-error" role="alert">{error}</div>}

          <form className="support-compose" onSubmit={submit}>
            <textarea
              aria-label="Message AI Support"
              maxLength={4000}
              onChange={(event) => setInput(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey) {
                  event.preventDefault()
                  void sendMessage(input)
                }
              }}
              placeholder="Write a message..."
              rows={1}
              value={input}
            />
            <button
              aria-label="Send message"
              className="support-send"
              disabled={loading || !input.trim()}
              type="submit"
            >
              <Send size={16} />
            </button>
          </form>
          <p className="support-disclaimer">AI responses can be inaccurate. Check your order for live updates.</p>
        </section>
      )}
      <button
        aria-expanded={open}
        aria-label={open ? 'Close AI Support' : 'Open AI Support'}
        className={`support-launcher ${open ? 'active' : ''}`}
        onClick={() => setOpen((value) => !value)}
        type="button"
      >
        {open ? <X size={20} /> : <><MessageCircle size={18} /><span>AI Support</span></>}
      </button>
    </div>
  )
}
